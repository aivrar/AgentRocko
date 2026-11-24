#ifndef AR_QEMU_SSH_CAPTURE_H
#define AR_QEMU_SSH_CAPTURE_H

/* Capture the owned local SSH child, with one deadline for output and exit.
 * No other thread may read these private pipe handles. A timeout does not
 * establish whether a remote command completed; callers must not retry it. */
#include "backend_types.h"

#ifdef _WIN32
#include <windows.h>

static linux_error_t qemu_capture_ssh(HANDLE process, HANDLE out, HANDLE err,
                                     uint32_t timeout_ms, growbuf_t *output,
                                     growbuf_t *errors, int *exit_code) {
    HANDLE pipes[2] = {out, err};
    growbuf_t *buffers[2] = {output, errors};
    int ended[2] = {0, 0};
    ULONGLONG start = GetTickCount64();
    linux_error_t result = LINUX_OK;
    *output = (growbuf_t){0};
    *errors = (growbuf_t){0};
    if (exit_code) *exit_code = -1;
    if (!timeout_ms) timeout_ms = 30000;
    if (growbuf_init(output, 4096) || growbuf_init(errors, 4096)) {
        result = LINUX_ERR_OUT_OF_MEMORY;
        goto finish;
    }
    for (;;) {
        int progressed = 0;
        ULONGLONG elapsed = GetTickCount64() - start;
        if (elapsed >= timeout_ms) { result = LINUX_ERR_TIMEOUT; break; }
        /* At most one chunk per stream per iteration: stderr cannot starve. */
        for (int i = 0; i < 2; ++i) {
            DWORD available = 0, count = 0;
            char buffer[8192];
            if (ended[i]) continue;
            if (!PeekNamedPipe(pipes[i], NULL, 0, NULL, &available, NULL)) {
                if (GetLastError() == ERROR_BROKEN_PIPE) { ended[i] = 1; continue; }
                result = LINUX_ERR_PIPE_FAILED;
                goto finish;
            }
            if (!available) continue;
            if (!ReadFile(pipes[i], buffer,
                          available < sizeof(buffer) ? available : sizeof(buffer),
                          &count, NULL)) {
                if (GetLastError() == ERROR_BROKEN_PIPE) { ended[i] = 1; continue; }
                result = LINUX_ERR_PIPE_FAILED;
                goto finish;
            }
            progressed |= count != 0;
            if (growbuf_append(buffers[i], buffer, count)) {
                result = LINUX_ERR_OUT_OF_MEMORY;
                goto finish;
            }
        }
        DWORD state = WaitForSingleObject(process, 0);
        if (state == WAIT_FAILED) { result = LINUX_ERR_EXEC_FAILED; break; }
        if (state == WAIT_OBJECT_0 && ended[0] && ended[1]) {
            DWORD code;
            if (!GetExitCodeProcess(process, &code)) result = LINUX_ERR_EXEC_FAILED;
            else if (exit_code) *exit_code = (int)code;
            break;
        }
        if (!progressed) {
            elapsed = GetTickCount64() - start;
            if (elapsed < timeout_ms)
                Sleep((DWORD)(timeout_ms - elapsed < 10 ? timeout_ms - elapsed : 10));
        }
    }
finish:
    if (result != LINUX_OK) {
        /* Termination and reaping are separate from the execution deadline. */
        if (WaitForSingleObject(process, 0) != WAIT_OBJECT_0) {
            if (!TerminateProcess(process, 1) ||
                WaitForSingleObject(process, 5000) != WAIT_OBJECT_0)
                result = LINUX_ERR_INTERNAL;
        }
    }
    return result;
}

#else
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static uint64_t qemu_capture_clock_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
}

static linux_error_t qemu_capture_ssh(pid_t pid, int pipe_fd, uint32_t timeout_ms,
                                     growbuf_t *output, int *exit_code) {
    uint64_t start = qemu_capture_clock_ms();
    int ended = 0, reaped = 0, status = 0;
    linux_error_t result = LINUX_OK;
    *output = (growbuf_t){0};
    if (exit_code) *exit_code = -1;
    if (!timeout_ms) timeout_ms = 30000;
    if (growbuf_init(output, 4096)) { result = LINUX_ERR_OUT_OF_MEMORY; goto finish; }
    int flags = fcntl(pipe_fd, F_GETFL);
    if (flags < 0 || fcntl(pipe_fd, F_SETFL, flags | O_NONBLOCK) < 0) {
        result = LINUX_ERR_PIPE_FAILED;
        goto finish;
    }
    for (;;) {
        uint64_t elapsed = qemu_capture_clock_ms() - start;
        if (elapsed >= timeout_ms) { result = LINUX_ERR_TIMEOUT; break; }
        if (!reaped) {
            pid_t waited = waitpid(pid, &status, WNOHANG);
            if (waited == pid) reaped = 1;
            else if (waited < 0 && errno != EINTR) {
                /* Do not signal a recycled PID if another reaper took it. */
                if (errno == ECHILD) reaped = 1;
                result = LINUX_ERR_EXEC_FAILED;
                break;
            }
        }
        if (reaped && ended) {
            if (exit_code && WIFEXITED(status)) *exit_code = WEXITSTATUS(status);
            break;
        }
        struct pollfd descriptor = {ended ? -1 : pipe_fd, POLLIN, 0};
        int delay = (int)(timeout_ms - elapsed < 10 ? timeout_ms - elapsed : 10);
        int ready = poll(&descriptor, 1, delay);
        if (ready < 0) {
            if (errno == EINTR) continue;
            result = LINUX_ERR_PIPE_FAILED;
            break;
        }
        if (descriptor.revents & (POLLERR | POLLNVAL)) {
            result = LINUX_ERR_PIPE_FAILED;
            break;
        }
        if (descriptor.revents & (POLLIN | POLLHUP)) {
            char buffer[8192];
            ssize_t count = read(pipe_fd, buffer, sizeof(buffer));
            if (count == 0) ended = 1;
            else if (count > 0) {
                if (growbuf_append(output, buffer, (size_t)count)) {
                    result = LINUX_ERR_OUT_OF_MEMORY;
                    break;
                }
            } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
                result = LINUX_ERR_PIPE_FAILED;
                break;
            }
        }
    }
finish:
    if (!reaped) {
        if (kill(pid, SIGKILL) < 0 && errno != ESRCH) return LINUX_ERR_INTERNAL;
        uint64_t cleanup_start = qemu_capture_clock_ms();
        for (;;) {
            pid_t waited = waitpid(pid, &status, WNOHANG);
            if (waited == pid) break;
            if (waited < 0 && errno != EINTR) return LINUX_ERR_INTERNAL;
            if (qemu_capture_clock_ms() - cleanup_start >= 5000)
                return LINUX_ERR_INTERNAL;
            poll(NULL, 0, 10);
        }
    }
    return result;
}
#endif
#endif
