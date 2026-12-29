/* Small helpers: logging, UTF-8/UTF-16, SHA-256 (CNG), paths and processes. */
#include "setup.h"

#include <bcrypt.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void ar_log(const char *format, ...) {
    va_list args;
    va_start(args, format);
    vfprintf(stdout, format, args);
    va_end(args);
    fputc('\n', stdout);
    fflush(stdout);
}

int ar_fail(const char *format, ...) {
    va_list args;
    va_start(args, format);
    fputs("error: ", stderr);
    vfprintf(stderr, format, args);
    va_end(args);
    fputc('\n', stderr);
    fflush(stderr);
    return 1;
}

wchar_t *ar_widen(const char *utf8) {
    int count = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, NULL, 0);
    if (count <= 0) return NULL;
    wchar_t *wide = (wchar_t *)calloc((size_t)count, sizeof(wchar_t));
    if (wide && MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, wide, count) <= 0) {
        free(wide);
        return NULL;
    }
    return wide;
}

char *ar_narrow(const wchar_t *wide) {
    int count = WideCharToMultiByte(CP_UTF8, 0, wide, -1, NULL, 0, NULL, NULL);
    if (count <= 0) return NULL;
    char *utf8 = (char *)calloc((size_t)count, 1);
    if (utf8 && WideCharToMultiByte(CP_UTF8, 0, wide, -1, utf8, count, NULL, NULL) <= 0) {
        free(utf8);
        return NULL;
    }
    return utf8;
}

static void to_hex(const unsigned char *digest, char out_hex[AR_SHA256_HEX]) {
    static const char digits[] = "0123456789abcdef";
    for (int i = 0; i < 32; i++) {
        out_hex[i * 2] = digits[digest[i] >> 4];
        out_hex[i * 2 + 1] = digits[digest[i] & 15];
    }
    out_hex[64] = '\0';
}

typedef struct {
    BCRYPT_ALG_HANDLE algorithm;
    BCRYPT_HASH_HANDLE hash;
} sha_state;

static int sha_open(sha_state *state) {
    memset(state, 0, sizeof(*state));
    if (BCryptOpenAlgorithmProvider(&state->algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) != 0) return 0;
    if (BCryptCreateHash(state->algorithm, &state->hash, NULL, 0, NULL, 0, 0) != 0) {
        BCryptCloseAlgorithmProvider(state->algorithm, 0);
        return 0;
    }
    return 1;
}

static void sha_close(sha_state *state) {
    if (state->hash) BCryptDestroyHash(state->hash);
    if (state->algorithm) BCryptCloseAlgorithmProvider(state->algorithm, 0);
}

int ar_sha256_buffer(const void *data, size_t size, char out_hex[AR_SHA256_HEX]) {
    sha_state state;
    unsigned char digest[32];
    if (!sha_open(&state)) return 0;
    int ok = size <= ULONG_MAX
        && BCryptHashData(state.hash, (PUCHAR)data, (ULONG)size, 0) == 0
        && BCryptFinishHash(state.hash, digest, sizeof(digest), 0) == 0;
    sha_close(&state);
    if (ok) to_hex(digest, out_hex);
    return ok;
}

int ar_sha256_file(const wchar_t *path, char out_hex[AR_SHA256_HEX], uint64_t *size) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                              FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    sha_state state;
    if (!sha_open(&state)) {
        CloseHandle(file);
        return 0;
    }
    enum { CHUNK = 1 << 20 };
    unsigned char *buffer = (unsigned char *)malloc(CHUNK);
    uint64_t total = 0;
    int ok = buffer != NULL;
    DWORD read = 0;
    while (ok) {
        BOOL got = ReadFile(file, buffer, CHUNK, &read, NULL);
        if (!got) {
            ok = 0;
            break;
        }
        if (read == 0) break;
        ok = BCryptHashData(state.hash, buffer, read, 0) == 0;
        total += read;
    }
    unsigned char digest[32];
    ok = ok && BCryptFinishHash(state.hash, digest, sizeof(digest), 0) == 0;
    free(buffer);
    sha_close(&state);
    CloseHandle(file);
    if (ok) {
        to_hex(digest, out_hex);
        if (size) *size = total;
    }
    return ok;
}

int ar_is_sha256_hex(const char *text) {
    if (!text || strlen(text) != 64) return 0;
    for (int i = 0; i < 64; i++) {
        char c = text[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    return 1;
}

/* Release file names are plain names: no separators, no traversal, no device names. */
int ar_is_safe_name(const char *name) {
    size_t length = name ? strlen(name) : 0;
    if (length == 0 || length >= AR_NAME_MAX || name[0] == '.') return 0;
    for (size_t i = 0; i < length; i++) {
        char c = name[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
              || c == '.' || c == '-' || c == '_' || c == '+')) return 0;
    }
    return strstr(name, "..") == NULL;
}

int ar_path_join(wchar_t *out, size_t capacity, const wchar_t *dir, const wchar_t *name) {
    int written = _snwprintf_s(out, capacity, _TRUNCATE, L"%ls\\%ls", dir, name);
    return written > 0;
}

int ar_ensure_directory(const wchar_t *path) {
    if (CreateDirectoryW(path, NULL)) return 1;
    DWORD err = GetLastError();
    if (err != ERROR_ALREADY_EXISTS) return 0;
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES
        && (attributes & FILE_ATTRIBUTE_DIRECTORY) && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT);
}

int ar_exe_directory(wchar_t *out, size_t capacity) {
    DWORD length = GetModuleFileNameW(NULL, out, (DWORD)capacity);
    if (length == 0 || length >= capacity) return 0;
    wchar_t *slash = wcsrchr(out, L'\\');
    if (!slash) return 0;
    *slash = L'\0';
    return 1;
}

int ar_run_process(const wchar_t *command_line, const wchar_t *working_dir, DWORD *exit_code) {
    size_t length = wcslen(command_line) + 1;
    wchar_t *mutable_line = (wchar_t *)calloc(length, sizeof(wchar_t));
    if (!mutable_line) return 0;
    wcscpy_s(mutable_line, length, command_line);
    STARTUPINFOW startup = {sizeof(startup)};
    PROCESS_INFORMATION process = {0};
    BOOL started = CreateProcessW(NULL, mutable_line, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                                  NULL, working_dir, &startup, &process);
    free(mutable_line);
    if (!started) return 0;
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    if (exit_code) *exit_code = code;
    return 1;
}
