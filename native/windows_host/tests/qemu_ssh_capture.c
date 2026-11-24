/* Real pipe/process regression cases; no QEMU image or network is required. */
#include "linux/qemu_ssh_capture.h"
#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>

static void delay_ms(unsigned milliseconds) {
#ifdef _WIN32
    Sleep(milliseconds);
#else
    struct timespec delay = {milliseconds / 1000, (milliseconds % 1000) * 1000000};
    while (nanosleep(&delay, &delay) < 0 && errno == EINTR) {}
#endif
}

static int child(const char *mode) {
    if (!strcmp(mode, "silent")) { delay_ms(10000); return 0; }
    if (!strcmp(mode, "closed")) {
#ifdef _WIN32
        CloseHandle(GetStdHandle(STD_OUTPUT_HANDLE));
        CloseHandle(GetStdHandle(STD_ERROR_HANDLE));
#else
        close(STDOUT_FILENO); close(STDERR_FILENO);
#endif
        delay_ms(10000); return 0;
    }
    if (!strcmp(mode, "nonzero")) {
        fputs("normal stdout", stdout); fputs("normal stderr", stderr); return 23;
    }
    char block[8192]; memset(block, 'x', sizeof(block));
    if (!strcmp(mode, "overflow")) {
        for (unsigned i = 0; i < GROWBUF_MAX_SIZE / sizeof(block) + 2; ++i)
            if (fwrite(block, 1, sizeof(block), stdout) != sizeof(block)) return 9;
        fflush(stdout); delay_ms(10000); return 0;
    }
    /* Fill stderr before stdout: sequential readers deadlock here. */
    for (int i = 0; i < 24; ++i) fwrite(block, 1, sizeof(block), stderr);
    fflush(stderr);
    for (int i = 0; i < 24; ++i) fwrite(block, 1, sizeof(block), stdout);
    fflush(stdout);
    return 0;
}

static int run_case(const char *executable, const char *mode,
                    linux_error_t expected, int expected_exit) {
    growbuf_t output, errors = {0};
    int code = -1, cleaned;
    uint32_t timeout = (!strcmp(mode, "silent") || !strcmp(mode, "closed")) ? 180 : 5000;
#ifdef _WIN32
    SECURITY_ATTRIBUTES attributes = {sizeof(attributes), NULL, TRUE};
    HANDLE out_read, out_write, err_read, err_write;
    assert(CreatePipe(&out_read, &out_write, &attributes, 0));
    assert(CreatePipe(&err_read, &err_write, &attributes, 0));
    assert(SetHandleInformation(out_read, HANDLE_FLAG_INHERIT, 0));
    assert(SetHandleInformation(err_read, HANDLE_FLAG_INHERIT, 0));
    STARTUPINFOA startup = {0}; PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESTDHANDLES;
    startup.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    startup.hStdOutput = out_write; startup.hStdError = err_write;
    char command[32768];
    int length = snprintf(command, sizeof(command), "\"%s\" --child %s", executable, mode);
    assert(length > 0 && (size_t)length < sizeof(command));
    assert(CreateProcessA(executable, command, NULL, NULL, TRUE, CREATE_NO_WINDOW,
                          NULL, NULL, &startup, &process));
    CloseHandle(process.hThread); CloseHandle(out_write); CloseHandle(err_write);
    ULONGLONG start = GetTickCount64();
    linux_error_t result = qemu_capture_ssh(process.hProcess, out_read, err_read,
                                           timeout, &output, &errors, &code);
    uint64_t elapsed = GetTickCount64() - start;
    cleaned = WaitForSingleObject(process.hProcess, 0) == WAIT_OBJECT_0;
    CloseHandle(process.hProcess); CloseHandle(out_read); CloseHandle(err_read);
#else
    (void)executable;
    int pipes[2]; assert(pipe(pipes) == 0);
    pid_t pid = fork(); assert(pid >= 0);
    if (pid == 0) {
        close(pipes[0]);
        assert(dup2(pipes[1], STDOUT_FILENO) >= 0);
        assert(dup2(pipes[1], STDERR_FILENO) >= 0);
        close(pipes[1]);
        int child_exit = child(mode); fflush(NULL); _exit(child_exit);
    }
    close(pipes[1]);
    uint64_t start = qemu_capture_clock_ms();
    linux_error_t result = qemu_capture_ssh(pid, pipes[0], timeout, &output, &code);
    uint64_t elapsed = qemu_capture_clock_ms() - start;
    close(pipes[0]);
    cleaned = waitpid(pid, NULL, WNOHANG) == -1 && errno == ECHILD;
#endif
    /* Either bound may fire first on a slower host. Both must reap the child. */
    int bounded_flood = !strcmp(mode, "overflow") && result == LINUX_ERR_TIMEOUT &&
                        output.len <= GROWBUF_MAX_SIZE && elapsed >= timeout;
    int passed = (result == expected || bounded_flood) && code == expected_exit && cleaned;
    if (expected == LINUX_ERR_TIMEOUT) passed &= elapsed >= timeout && elapsed < 2000;
    if (!strcmp(mode, "both")) passed &= output.len + errors.len == 48 * 8192;
    if (!strcmp(mode, "nonzero")) passed &= output.len + errors.len == 26;
    if (expected == LINUX_ERR_OUT_OF_MEMORY)
        passed &= output.len <= GROWBUF_MAX_SIZE && elapsed < timeout + 2000;
    printf("{\"case\":\"%s\",\"passed\":%s,\"result\":%d,\"exit_code\":%d,"
           "\"elapsed_ms\":%llu,\"bytes\":%llu,\"child_reaped\":%s}\n", mode, passed ? "true" : "false",
           (int)result, code, (unsigned long long)elapsed,
           (unsigned long long)(output.len + errors.len), cleaned ? "true" : "false");
    fflush(stdout);
    growbuf_free(&output); growbuf_free(&errors);
    return !passed;
}

int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--child")) return child(argv[2]);
    int failures = 0;
    if (argc == 1 || !strcmp(argv[1], "nonzero")) failures += run_case(argv[0], "nonzero", LINUX_OK, 23);
    if (argc == 1 || !strcmp(argv[1], "both")) failures += run_case(argv[0], "both", LINUX_OK, 0);
    if (argc == 1 || !strcmp(argv[1], "silent")) failures += run_case(argv[0], "silent", LINUX_ERR_TIMEOUT, -1);
    if (argc == 1 || !strcmp(argv[1], "closed")) failures += run_case(argv[0], "closed", LINUX_ERR_TIMEOUT, -1);
    if (argc == 1 || !strcmp(argv[1], "overflow")) failures += run_case(argv[0], "overflow", LINUX_ERR_OUT_OF_MEMORY, -1);
    return failures ? 1 : 0;
}
