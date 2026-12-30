/* Small helpers: logging, UTF-8/UTF-16, SHA-256 (CNG), paths and processes. */
#include "setup.h"

#include <bcrypt.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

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

static int is_path_sep(wchar_t c) {
    return c == L'\\' || c == L'/';
}

static int is_plain_directory(const wchar_t *path) {
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES
        && (attributes & FILE_ATTRIBUTE_DIRECTORY)
        && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT);
}

int ar_parent_directory(const wchar_t *path, wchar_t *out, size_t capacity) {
    if (!path || !out || capacity == 0) return 0;
    size_t len = wcslen(path);
    if (len == 0) return 0;
    while (len > 1 && is_path_sep(path[len - 1])) {
        if (len == 3 && path[1] == L':') break;
        if (len == 2 && is_path_sep(path[0]) && is_path_sep(path[1])) break;
        len--;
    }
    if ((len == 3 && path[1] == L':' && is_path_sep(path[2]))
        || (len == 2 && path[1] == L':')
        || (len == 1 && is_path_sep(path[0]))) {
        return 0;
    }
    size_t unc_root_end = 0;
    if (len >= 2 && is_path_sep(path[0]) && is_path_sep(path[1])) {
        size_t i = 2;
        while (i < len && !is_path_sep(path[i])) i++;
        if (i >= len) return 0;
        while (i < len && is_path_sep(path[i])) i++;
        if (i >= len) return 0;
        while (i < len && !is_path_sep(path[i])) i++;
        unc_root_end = i;
        if (unc_root_end >= len) return 0;
    }
    size_t slash = len;
    while (slash > unc_root_end && !is_path_sep(path[slash - 1])) slash--;
    if (slash == 0) return 0;
    size_t parent_len = slash - 1;
    while (parent_len > 1 && is_path_sep(path[parent_len - 1])) {
        if (parent_len == 3 && path[1] == L':') break;
        if (unc_root_end > 0 && parent_len <= unc_root_end) break;
        parent_len--;
    }
    if (parent_len == 2 && path[1] == L':') {
        if (capacity < 4) return 0;
        out[0] = path[0];
        out[1] = L':';
        out[2] = L'\\';
        out[3] = L'\0';
        return 1;
    }
    if (parent_len == 0) {
        if (capacity < 2) return 0;
        out[0] = L'\\';
        out[1] = L'\0';
        return 1;
    }
    if (parent_len >= capacity) return 0;
    wmemmove(out, path, parent_len);
    out[parent_len] = L'\0';
    return 1;
}

int ar_ensure_directory(const wchar_t *path) {
    if (!path || !*path) return 0;
    size_t len = wcslen(path);
    wchar_t *clean = (wchar_t *)calloc(len + 1, sizeof(wchar_t));
    if (!clean) return 0;
    wmemcpy(clean, path, len + 1);
    while (len > 1 && is_path_sep(clean[len - 1])) {
        if (len == 3 && clean[1] == L':') break;
        if (len == 2 && is_path_sep(clean[0]) && is_path_sep(clean[1])) break;
        clean[--len] = L'\0';
    }
    DWORD attributes = GetFileAttributesW(clean);
    if (attributes != INVALID_FILE_ATTRIBUTES) {
        int ok = (attributes & FILE_ATTRIBUTE_DIRECTORY) && !(attributes & FILE_ATTRIBUTE_REPARSE_POINT);
        free(clean);
        return ok;
    }
    if (CreateDirectoryW(clean, NULL)) {
        free(clean);
        return 1;
    }
    DWORD err = GetLastError();
    if (err == ERROR_ALREADY_EXISTS) {
        int ok = is_plain_directory(clean);
        free(clean);
        return ok;
    }
    if (err != ERROR_PATH_NOT_FOUND) {
        free(clean);
        return 0;
    }
    wchar_t *parent = (wchar_t *)calloc(len + 2, sizeof(wchar_t));
    if (!parent) {
        free(clean);
        return 0;
    }
    int ok = 0;
    if (ar_parent_directory(clean, parent, len + 2) && ar_ensure_directory(parent)) {
        if (CreateDirectoryW(clean, NULL)) {
            ok = 1;
        } else if (GetLastError() == ERROR_ALREADY_EXISTS) {
            ok = is_plain_directory(clean);
        }
    }
    free(parent);
    free(clean);
    return ok;
}

void ar_trim_trailing_slashes(wchar_t *text) {
    if (!text) return;
    size_t len = wcslen(text);
    while (len > 0 && text[len - 1] == L'/') {
        text[--len] = L'\0';
    }
}

int ar_url_join(wchar_t *out, size_t capacity, const wchar_t *base, const wchar_t *leaf) {
    if (!out || capacity == 0 || !base || !leaf || !*leaf) return 0;
    size_t base_len = wcslen(base);
    while (base_len > 0 && base[base_len - 1] == L'/') base_len--;
    if (base_len == 0) return 0;
    while (*leaf == L'/') leaf++;
    if (!*leaf) return 0;
    size_t leaf_len = wcslen(leaf);
    if (base_len > capacity - 2 || leaf_len > capacity - 2 - base_len) return 0;
    wmemcpy(out, base, base_len);
    out[base_len] = L'/';
    wmemcpy(out + base_len + 1, leaf, leaf_len + 1);
    return 1;
}

int ar_layer_already_placed(const ar_layer *layer, const wchar_t *linux_dir) {
    if (!layer || !linux_dir || strcmp(layer->kind, "app") == 0) return 0;
    wchar_t *name = ar_widen(layer->file_name);
    if (!name) return 0;
    wchar_t target[MAX_PATH * 2];
    int joined = ar_path_join(target, ARRAYSIZE(target), linux_dir, name);
    free(name);
    if (!joined) return 0;
    WIN32_FILE_ATTRIBUTE_DATA info;
    if (!GetFileAttributesExW(target, GetFileExInfoStandard, &info)) return 0;
    if (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) return 0;
    uint64_t disk_size = ((uint64_t)info.nFileSizeHigh << 32) | info.nFileSizeLow;
    if (disk_size != layer->bytes) return 0;
    char actual[AR_SHA256_HEX];
    uint64_t size = 0;
    return ar_sha256_file(target, actual, &size)
        && size == layer->bytes
        && strcmp(actual, layer->sha256) == 0;
}

void ar_installed_free(ar_installed_table *table) {
    if (!table) return;
    free(table->entries);
    table->entries = NULL;
    table->count = 0;
    table->capacity = 0;
}

int ar_installed_upsert(ar_installed_table *table, const char *id, const char *sha256, const char *place) {
    if (!table || !id || !sha256 || !place) return 1;
    size_t id_len = strlen(id), sha_len = strlen(sha256), place_len = strlen(place);
    if (id_len == 0 || id_len >= AR_NAME_MAX
        || sha_len == 0 || sha_len >= AR_SHA256_HEX
        || place_len == 0 || place_len >= sizeof(table->entries[0].place)) {
        return 1;
    }
    for (size_t i = 0; i < table->count; i++) {
        if (strcmp(table->entries[i].id, id) == 0) {
            memcpy(table->entries[i].sha256, sha256, sha_len + 1);
            memcpy(table->entries[i].place, place, place_len + 1);
            return 0;
        }
    }
    if (table->count == table->capacity) {
        size_t next = table->capacity ? table->capacity * 2 : 16;
        if (next < table->capacity || next > SIZE_MAX / sizeof(ar_installed_entry)) return 1;
        ar_installed_entry *grown = (ar_installed_entry *)realloc(table->entries, next * sizeof(ar_installed_entry));
        if (!grown) return 1;
        table->entries = grown;
        table->capacity = next;
    }
    ar_installed_entry *entry = &table->entries[table->count++];
    memcpy(entry->id, id, id_len + 1);
    memcpy(entry->sha256, sha256, sha_len + 1);
    memcpy(entry->place, place, place_len + 1);
    return 0;
}

int ar_installed_load(const wchar_t *path, ar_installed_table *table) {
    if (!path || !table) return 1;
    memset(table, 0, sizeof(*table));
    if (GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES) {
        DWORD err = GetLastError();
        if (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND) return 0;
        return ar_fail("cannot inspect installed.tsv");
    }
    FILE *file = NULL;
    if (_wfopen_s(&file, path, L"rb") != 0 || !file) return ar_fail("cannot read installed.tsv");
    char line[512];
    while (fgets(line, sizeof(line), file)) {
        char id[AR_NAME_MAX], sha[AR_SHA256_HEX], place[256];
        if (sscanf_s(line, "%95[^\t]\t%64[^\t]\t%255[^\r\n]",
                     id, (unsigned)sizeof(id),
                     sha, (unsigned)sizeof(sha),
                     place, (unsigned)sizeof(place)) != 3) {
            continue;
        }
        if (ar_installed_upsert(table, id, sha, place) != 0) {
            fclose(file);
            ar_installed_free(table);
            return ar_fail("cannot load installed.tsv");
        }
    }
    int read_error = ferror(file);
    fclose(file);
    if (read_error) {
        ar_installed_free(table);
        return ar_fail("cannot read installed.tsv");
    }
    return 0;
}

int ar_installed_save_atomic(const wchar_t *path, const ar_installed_table *table) {
    if (!path || !table) return ar_fail("cannot record installed layers");
    wchar_t temp_path[MAX_PATH * 2 + 64];
    int written_name = _snwprintf_s(temp_path, ARRAYSIZE(temp_path), _TRUNCATE,
                                    L"%ls.tmp.%lu", path, (unsigned long)GetCurrentProcessId());
    if (written_name <= 0) return ar_fail("cannot record installed layers");
    HANDLE file = CreateFileW(temp_path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return ar_fail("cannot record installed layers");
    int ok = 1;
    for (size_t i = 0; ok && i < table->count; i++) {
        char row[512];
        int length = snprintf(row, sizeof(row), "%s\t%s\t%s\n",
                              table->entries[i].id, table->entries[i].sha256, table->entries[i].place);
        if (length <= 0 || (size_t)length >= sizeof(row)) {
            ok = 0;
            break;
        }
        DWORD wrote = 0;
        ok = WriteFile(file, row, (DWORD)length, &wrote, NULL) && wrote == (DWORD)length;
    }
    if (ok) ok = FlushFileBuffers(file) != 0;
    CloseHandle(file);
    if (!ok || !MoveFileExW(temp_path, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(temp_path);
        return ar_fail("cannot record installed layers");
    }
    return 0;
}

int ar_verify_installed(const wchar_t *dir, const wchar_t *installed_path, int *checked_out, int *problems_out) {
    FILE *installed = NULL;
    if (_wfopen_s(&installed, installed_path, L"rb") != 0 || !installed) {
        return ar_fail("nothing has been installed in this folder yet");
    }
    char line[512];
    int problems = 0, checked = 0;
    while (fgets(line, sizeof(line), installed)) {
        char id[AR_NAME_MAX], sha[AR_SHA256_HEX], place[256];
        if (sscanf_s(line, "%95[^\t]\t%64[^\t]\t%255[^\r\n]",
                     id, (unsigned)sizeof(id),
                     sha, (unsigned)sizeof(sha),
                     place, (unsigned)sizeof(place)) != 3) continue;
        if (strcmp(place, "extracted") == 0) continue;   /* app files are checked by the app itself */
        if (strncmp(place, "linux\\", 6) != 0 || !ar_is_safe_name(place + 6)) {
            ar_log("invalid placement in installed.tsv: %s (%s)", id, place);
            problems++;
            checked++;
            continue;
        }
        wchar_t *wide = ar_widen(place), path[MAX_PATH * 2];
        if (!wide || !ar_path_join(path, ARRAYSIZE(path), dir, wide)) {
            free(wide);
            ar_log("invalid placement in installed.tsv: %s (%s)", id, place);
            problems++;
            checked++;
            continue;
        }
        free(wide);
        char actual[AR_SHA256_HEX];
        checked++;
        if (!ar_sha256_file(path, actual, NULL) || strcmp(actual, sha) != 0) {
            ar_log("changed or missing: %s (%s)", id, place);
            problems++;
        }
    }
    fclose(installed);
    if (checked_out) *checked_out = checked;
    if (problems_out) *problems_out = problems;
    ar_log(problems ? "%d of %d layer files need repair" : "%d layer files verified",
           problems ? problems : checked, checked);
    return problems ? 1 : 0;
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
