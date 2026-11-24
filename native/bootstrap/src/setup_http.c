/* Verified, resumable HTTPS downloads with WinHTTP (honours the system proxy). */
#include "setup.h"

#include <winhttp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    HINTERNET session, connection, request;
} http_handles;

static void close_handles(http_handles *h) {
    if (h->request) WinHttpCloseHandle(h->request);
    if (h->connection) WinHttpCloseHandle(h->connection);
    if (h->session) WinHttpCloseHandle(h->session);
    memset(h, 0, sizeof(*h));
}

/* Opens a GET; returns the HTTP status (0 on transport failure). */
static DWORD open_get(const wchar_t *url, const ar_http_options *options, uint64_t offset, http_handles *h) {
    memset(h, 0, sizeof(*h));
    URL_COMPONENTSW parts = {sizeof(parts)};
    wchar_t host[256], path[4096];
    parts.lpszHostName = host;
    parts.dwHostNameLength = ARRAYSIZE(host);
    parts.lpszUrlPath = path;
    parts.dwUrlPathLength = ARRAYSIZE(path);
    wchar_t extra[4096];
    parts.lpszExtraInfo = extra;
    parts.dwExtraInfoLength = ARRAYSIZE(extra);
    if (!WinHttpCrackUrl(url, 0, 0, &parts)) return 0;
    int secure = parts.nScheme == INTERNET_SCHEME_HTTPS;
    int local = _wcsicmp(host, L"127.0.0.1") == 0 || _wcsicmp(host, L"localhost") == 0;
    if (!secure && !(options->allow_http_localhost && local)) {
        ar_fail("refusing a non-HTTPS download source");
        return 0;
    }
    wchar_t object[8192];
    _snwprintf_s(object, ARRAYSIZE(object), _TRUNCATE, L"%ls%ls", path, extra);
    h->session = WinHttpOpen(L"AgentRockoSetup/0.1", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                             WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!h->session) return 0;
    WinHttpSetTimeouts(h->session, 30000, 30000, 60000, 120000);
    /* Never follow a redirect from HTTPS down to HTTP. */
    DWORD policy = WINHTTP_OPTION_REDIRECT_POLICY_DISALLOW_HTTPS_TO_HTTP;
    WinHttpSetOption(h->session, WINHTTP_OPTION_REDIRECT_POLICY, &policy, sizeof(policy));
    h->connection = WinHttpConnect(h->session, host, parts.nPort, 0);
    if (!h->connection) return 0;
    h->request = WinHttpOpenRequest(h->connection, L"GET", object, NULL, WINHTTP_NO_REFERER,
                                    WINHTTP_DEFAULT_ACCEPT_TYPES, secure ? WINHTTP_FLAG_SECURE : 0);
    if (!h->request) return 0;
    wchar_t range[64] = L"";
    if (offset > 0) _snwprintf_s(range, ARRAYSIZE(range), _TRUNCATE, L"Range: bytes=%llu-\r\n", offset);
    if (!WinHttpSendRequest(h->request, offset ? range : WINHTTP_NO_ADDITIONAL_HEADERS,
                            offset ? (DWORD)-1L : 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0)
        || !WinHttpReceiveResponse(h->request, NULL)) return 0;
    DWORD status = 0, length = sizeof(status);
    WinHttpQueryHeaders(h->request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                        WINHTTP_HEADER_NAME_BY_INDEX, &status, &length, WINHTTP_NO_HEADER_INDEX);
    return status;
}

int ar_http_get_small(const wchar_t *url, const ar_http_options *options, char **body, size_t *size, size_t limit) {
    http_handles h;
    DWORD status = open_get(url, options, 0, &h);
    if (status != 200) {
        close_handles(&h);
        return ar_fail("could not fetch the release index (HTTP %lu)", (unsigned long)status);
    }
    char *buffer = (char *)malloc(limit + 1);
    size_t total = 0;
    DWORD read = 0;
    while (buffer && WinHttpReadData(h.request, buffer + total, (DWORD)(limit + 1 - total), &read) && read > 0) {
        total += read;
        if (total > limit) break;
    }
    close_handles(&h);
    if (!buffer || total == 0 || total > limit) {
        free(buffer);
        return ar_fail("release index is missing or exceeds its size bound");
    }
    buffer[total] = '\0';
    *body = buffer;
    *size = total;
    return 0;
}

static uint64_t file_size(const wchar_t *path) {
    WIN32_FILE_ATTRIBUTE_DATA data;
    if (!GetFileAttributesExW(path, GetFileExInfoStandard, &data)) return 0;
    return ((uint64_t)data.nFileSizeHigh << 32) | data.nFileSizeLow;
}

/* One attempt: continue a .part file from its current size. 0 = complete, 1 = retry, 2 = fatal. */
static int attempt(const wchar_t *url, const wchar_t *partial, uint64_t expected, const ar_http_options *options) {
    uint64_t offset = file_size(partial);
    if (offset > expected) {
        DeleteFileW(partial);
        offset = 0;
    }
    if (offset == expected) return 0;
    http_handles h;
    DWORD status = open_get(url, options, offset, &h);
    if (status == 200 && offset > 0) {
        offset = 0;                              /* server ignored Range: restart cleanly */
    } else if (status != 206 && !(status == 200 && offset == 0)) {
        close_handles(&h);
        return (status == 404 || status == 403 || status == 410) ? 2 : 1;
    }
    HANDLE file = CreateFileW(partial, GENERIC_WRITE, 0, NULL, offset ? OPEN_ALWAYS : CREATE_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        close_handles(&h);
        return 2;
    }
    LARGE_INTEGER position;
    position.QuadPart = (LONGLONG)offset;
    SetFilePointerEx(file, position, NULL, FILE_BEGIN);
    SetEndOfFile(file);
    enum { CHUNK = 1 << 20 };
    char *buffer = (char *)malloc(CHUNK);
    uint64_t written_total = offset;
    int outcome = buffer ? 1 : 2;
    DWORD read = 0, written = 0;
    uint64_t next_report = written_total + (256ull << 20);
    while (buffer && WinHttpReadData(h.request, buffer, CHUNK, &read)) {
        if (read == 0) {
            outcome = written_total == expected ? 0 : 1;
            break;
        }
        if (written_total + read > expected || !WriteFile(file, buffer, read, &written, NULL) || written != read) {
            outcome = 2;
            break;
        }
        written_total += read;
        if (written_total >= next_report) {
            ar_log("  %.0f / %.0f MiB", written_total / 1048576.0, expected / 1048576.0);
            next_report += 256ull << 20;
        }
    }
    free(buffer);
    FlushFileBuffers(file);
    CloseHandle(file);
    close_handles(&h);
    return outcome;
}

int ar_http_download(const wchar_t *url, const wchar_t *destination, uint64_t expected_bytes,
                     const char *expected_sha256, const ar_http_options *options) {
    char actual[AR_SHA256_HEX];
    uint64_t actual_size = 0;
    if (ar_sha256_file(destination, actual, &actual_size)
        && actual_size == expected_bytes && strcmp(actual, expected_sha256) == 0) return 0;
    DeleteFileW(destination);
    wchar_t partial[MAX_PATH * 4];
    _snwprintf_s(partial, ARRAYSIZE(partial), _TRUNCATE, L"%ls.part", destination);
    static const DWORD delays[] = {1000, 2000, 5000, 10000, 20000};
    int attempts = options->max_attempts > 0 ? options->max_attempts : 5;
    for (int i = 0; i < attempts; i++) {
        int outcome = attempt(url, partial, expected_bytes, options);
        if (outcome == 0) {
            if (!ar_sha256_file(partial, actual, &actual_size)
                || actual_size != expected_bytes || strcmp(actual, expected_sha256) != 0) {
                DeleteFileW(partial);        /* corrupt: never keep or resume from bad bytes */
                ar_log("  checksum mismatch; downloading again");
                continue;
            }
            if (!MoveFileExW(partial, destination, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
                return ar_fail("could not finalize a verified download");
            return 0;
        }
        if (outcome == 2) break;
        Sleep(delays[i < 5 ? i : 4]);
    }
    return ar_fail("download failed after retries; run setup again to resume");
}
