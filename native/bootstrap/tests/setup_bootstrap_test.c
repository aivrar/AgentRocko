/* Unit and local integration checks for bootstrapper fixes:
 *   1. Recursive ar_ensure_directory (nested parents, trailing slashes, file/reparse refusals)
 *   2. Ancestor-walk free-space checks on non-existent --dir paths
 *   3. Stripping trailing '/' from --source URLs
 *   4. Skipping re-download/join when linux\<file> already matches sha256 + size
 *   5. Keyed-by-layer-id atomic installed.tsv updates so verify passes after updates
 */
#include <winsock2.h>
#include <ws2tcpip.h>
#include "setup.h"

#include <process.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures = 0;
#define CHECK(condition) do { \
    if (!(condition)) { \
        fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition); \
        failures++; \
    } \
} while (0)

static int write_bytes(const wchar_t *path, const void *data, size_t size) {
    HANDLE file = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    DWORD written = 0;
    int ok = WriteFile(file, data, (DWORD)size, &written, NULL) && written == (DWORD)size;
    CloseHandle(file);
    return ok;
}

static char *read_text_file(const wchar_t *path) {
    FILE *file = NULL;
    if (_wfopen_s(&file, path, L"rb") != 0 || !file) return NULL;
    if (fseek(file, 0, SEEK_END) != 0) { fclose(file); return NULL; }
    long size = ftell(file);
    if (size < 0 || fseek(file, 0, SEEK_SET) != 0) { fclose(file); return NULL; }
    char *buf = (char *)calloc((size_t)size + 1, 1);
    if (!buf) { fclose(file); return NULL; }
    if (size > 0 && fread(buf, 1, (size_t)size, file) != (size_t)size) {
        free(buf);
        fclose(file);
        return NULL;
    }
    fclose(file);
    return buf;
}

static void remove_tree(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    if (attr == INVALID_FILE_ATTRIBUTES) return;
    if (attr & FILE_ATTRIBUTE_REPARSE_POINT) {
        RemoveDirectoryW(path);
        return;
    }
    if (!(attr & FILE_ATTRIBUTE_DIRECTORY)) {
        DeleteFileW(path);
        return;
    }
    wchar_t pattern[MAX_PATH * 2];
    if (!ar_path_join(pattern, ARRAYSIZE(pattern), path, L"*")) return;
    WIN32_FIND_DATAW data;
    HANDLE find = FindFirstFileW(pattern, &data);
    if (find != INVALID_HANDLE_VALUE) {
        do {
            if (wcscmp(data.cFileName, L".") == 0 || wcscmp(data.cFileName, L"..") == 0) continue;
            wchar_t child[MAX_PATH * 2];
            if (ar_path_join(child, ARRAYSIZE(child), path, data.cFileName)) {
                remove_tree(child);
            }
        } while (FindNextFileW(find, &data));
        FindClose(find);
    }
    RemoveDirectoryW(path);
}

static int make_temp_root(wchar_t *out, size_t capacity) {
    wchar_t base[MAX_PATH];
    DWORD len = GetTempPathW(ARRAYSIZE(base), base);
    if (len == 0 || len >= ARRAYSIZE(base)) return 0;
    while (len > 3 && (base[len - 1] == L'\\' || base[len - 1] == L'/')) base[--len] = L'\0';
    _snwprintf_s(out, capacity, _TRUNCATE, L"%ls\\ar-bootstrap-test-%lu-%llu",
                 base, (unsigned long)GetCurrentProcessId(), (unsigned long long)GetTickCount64());
    return ar_ensure_directory(out);
}

static wchar_t find_absent_drive(void) {
    DWORD mask = GetLogicalDrives();
    for (int i = 25; i >= 3; i--) {
        if ((mask & (1u << i)) == 0) return (wchar_t)(L'A' + i);
    }
    return 0;
}

static void test_parent_and_ensure_directory(const wchar_t *root) {
    wchar_t out[MAX_PATH];
    CHECK(!ar_parent_directory(L"E:\\", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"E:\\\\", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"E:", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"\\", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"single", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"\\\\server\\share", out, ARRAYSIZE(out)));
    CHECK(!ar_parent_directory(L"\\\\server\\share\\", out, ARRAYSIZE(out)));

    CHECK(ar_parent_directory(L"E:\\AgentRocko", out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\") == 0);
    CHECK(ar_parent_directory(L"E:\\AgentRocko\\", out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\") == 0);
    CHECK(ar_parent_directory(L"E:\\a\\b\\c", out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\a\\b") == 0);
    CHECK(ar_parent_directory(L"E:\\a\\b\\\\c\\", out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\a\\b") == 0);
    CHECK(ar_parent_directory(L"\\\\server\\share\\sub", out, ARRAYSIZE(out))
          && wcscmp(out, L"\\\\server\\share") == 0);
    CHECK(ar_parent_directory(L"\\\\server\\share\\sub\\leaf", out, ARRAYSIZE(out))
          && wcscmp(out, L"\\\\server\\share\\sub") == 0);
    CHECK(ar_parent_directory(L"rel\\child", out, ARRAYSIZE(out)) && wcscmp(out, L"rel") == 0);

    /* In-place parent walk works without undefined overlap behavior. */
    wcscpy_s(out, ARRAYSIZE(out), L"E:\\x\\y");
    CHECK(ar_parent_directory(out, out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\x") == 0);
    CHECK(ar_parent_directory(out, out, ARRAYSIZE(out)) && wcscmp(out, L"E:\\") == 0);
    CHECK(!ar_parent_directory(out, out, ARRAYSIZE(out)));

    /* Recursive creation of deeply nested missing parents. */
    wchar_t nested[MAX_PATH * 2];
    _snwprintf_s(nested, ARRAYSIZE(nested), _TRUNCATE, L"%ls\\deep\\a\\b\\c", root);
    CHECK(GetFileAttributesW(nested) == INVALID_FILE_ATTRIBUTES);
    CHECK(ar_ensure_directory(nested));
    DWORD attr = GetFileAttributesW(nested);
    CHECK(attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY) != 0);
    /* Idempotent with and without trailing separator. */
    CHECK(ar_ensure_directory(nested));
    wchar_t with_slash[MAX_PATH * 2];
    _snwprintf_s(with_slash, ARRAYSIZE(with_slash), _TRUNCATE, L"%ls\\deep2\\x\\y\\", root);
    CHECK(ar_ensure_directory(with_slash));

    /* Drive root of temp folder is an existing plain directory. */
    wchar_t drive_root[4] = {root[0], L':', L'\\', L'\0'};
    CHECK(ar_ensure_directory(drive_root));

    /* Regular file as leaf or ancestor must be refused. */
    wchar_t blocker[MAX_PATH * 2], under_blocker[MAX_PATH * 2];
    ar_path_join(blocker, ARRAYSIZE(blocker), root, L"blocker.file");
    CHECK(write_bytes(blocker, "x", 1));
    CHECK(!ar_ensure_directory(blocker));
    _snwprintf_s(under_blocker, ARRAYSIZE(under_blocker), _TRUNCATE, L"%ls\\child\\leaf", blocker);
    CHECK(!ar_ensure_directory(under_blocker));

    /* Reparse point (directory junction) must still be refused by ar_ensure_directory. */
    wchar_t junc_target[MAX_PATH * 2], junc_link[MAX_PATH * 2], mklink_cmd[MAX_PATH * 4];
    ar_path_join(junc_target, ARRAYSIZE(junc_target), root, L"junc_target");
    ar_path_join(junc_link, ARRAYSIZE(junc_link), root, L"junc_link");
    CHECK(ar_ensure_directory(junc_target));
    _snwprintf_s(mklink_cmd, ARRAYSIZE(mklink_cmd), _TRUNCATE,
                 L"cmd.exe /d /c mklink /J \"%ls\" \"%ls\" >nul", junc_link, junc_target);
    DWORD mk_code = 1;
    if (ar_run_process(mklink_cmd, root, &mk_code) && mk_code == 0) {
        CHECK(!ar_ensure_directory(junc_link));
    }

    /* Absent drive fails cleanly without infinite recursion. */
    wchar_t absent = find_absent_drive();
    if (absent) {
        wchar_t missing_drive[64];
        _snwprintf_s(missing_drive, ARRAYSIZE(missing_drive), _TRUNCATE, L"%lc:\\nope\\nested", absent);
        CHECK(!ar_ensure_directory(missing_drive));
    }
}

static void test_free_space_ancestor_walk(const wchar_t *root) {
    ULONGLONG existing_free = 0, nested_free = 0, slash_free = 0;
    CHECK(ar_free_space_bytes(root, &existing_free) && existing_free > 0);

    wchar_t missing_nested[MAX_PATH * 2];
    _snwprintf_s(missing_nested, ARRAYSIZE(missing_nested), _TRUNCATE, L"%ls\\no_such_a\\no_such_b\\no_such_c", root);
    CHECK(GetFileAttributesW(missing_nested) == INVALID_FILE_ATTRIBUTES);
    CHECK(ar_free_space_bytes(missing_nested, &nested_free) && nested_free > 0);

    /* Free space on non-existent nested path should be on the same volume as root. */
    ULONGLONG diff = existing_free > nested_free ? existing_free - nested_free : nested_free - existing_free;
    CHECK(diff < (1ull << 30));

    wchar_t missing_slash[MAX_PATH * 2];
    _snwprintf_s(missing_slash, ARRAYSIZE(missing_slash), _TRUNCATE, L"%ls\\no_such_slash\\sub\\", root);
    CHECK(ar_free_space_bytes(missing_slash, &slash_free) && slash_free > 0);

    /* ar_run_checks uses the ancestor walk too. */
    ar_checks checks;
    ar_run_checks(missing_nested, &checks);
    CHECK(checks.free_bytes > 0);

    wchar_t absent = find_absent_drive();
    if (absent) {
        wchar_t missing_drive[64];
        _snwprintf_s(missing_drive, ARRAYSIZE(missing_drive), _TRUNCATE, L"%lc:\\missing\\dir", absent);
        ULONGLONG none = 12345;
        CHECK(!ar_free_space_bytes(missing_drive, &none) && none == 0);
    }
}

static void test_source_url_trailing_slashes(void) {
    wchar_t source[128];
    wcscpy_s(source, ARRAYSIZE(source), L"https://example.com/releases/v1///");
    ar_trim_trailing_slashes(source);
    CHECK(wcscmp(source, L"https://example.com/releases/v1") == 0);

    wcscpy_s(source, ARRAYSIZE(source), L"http://127.0.0.1:8080/");
    ar_trim_trailing_slashes(source);
    CHECK(wcscmp(source, L"http://127.0.0.1:8080") == 0);

    wchar_t url[256];
    CHECK(ar_url_join(url, ARRAYSIZE(url), L"https://example.com/rel", L"release.index")
          && wcscmp(url, L"https://example.com/rel/release.index") == 0);
    CHECK(ar_url_join(url, ARRAYSIZE(url), L"https://example.com/rel/", L"release.index")
          && wcscmp(url, L"https://example.com/rel/release.index") == 0);
    CHECK(ar_url_join(url, ARRAYSIZE(url), L"https://example.com/rel///", L"base.part000")
          && wcscmp(url, L"https://example.com/rel/base.part000") == 0);
    CHECK(ar_url_join(url, ARRAYSIZE(url), L"http://127.0.0.1:9000/", L"/release.index")
          && wcscmp(url, L"http://127.0.0.1:9000/release.index") == 0);
    CHECK(!ar_url_join(url, 8, L"https://example.com", L"release.index"));
    CHECK(!ar_url_join(url, ARRAYSIZE(url), L"///", L"release.index"));
    CHECK(!ar_url_join(url, ARRAYSIZE(url), L"https://example.com", L""));
}

static void test_layer_already_placed(const wchar_t *root) {
    wchar_t linux_dir[MAX_PATH * 2];
    ar_path_join(linux_dir, ARRAYSIZE(linux_dir), root, L"placed_linux");
    CHECK(ar_ensure_directory(linux_dir));

    const char *payload = "rootfs-archive-bytes-v1";
    size_t payload_len = strlen(payload);
    char sha[AR_SHA256_HEX];
    CHECK(ar_sha256_buffer(payload, payload_len, sha));

    ar_layer layer;
    memset(&layer, 0, sizeof(layer));
    strcpy_s(layer.id, sizeof(layer.id), "base");
    strcpy_s(layer.kind, sizeof(layer.kind), "rootfs-base");
    strcpy_s(layer.file_name, sizeof(layer.file_name), "rootfs.tar.gz");
    layer.bytes = payload_len;
    strcpy_s(layer.sha256, sizeof(layer.sha256), sha);

    /* Missing file -> not placed. */
    CHECK(!ar_layer_already_placed(&layer, linux_dir));

    wchar_t file_path[MAX_PATH * 2];
    ar_path_join(file_path, ARRAYSIZE(file_path), linux_dir, L"rootfs.tar.gz");

    /* Wrong size -> not placed. */
    CHECK(write_bytes(file_path, "short", 5));
    CHECK(!ar_layer_already_placed(&layer, linux_dir));

    /* Same size, wrong content/hash -> not placed. */
    CHECK(write_bytes(file_path, "rootfs-archive-bytes-XX", payload_len));
    CHECK(!ar_layer_already_placed(&layer, linux_dir));

    /* Exact match -> already placed! */
    CHECK(write_bytes(file_path, payload, payload_len));
    CHECK(ar_layer_already_placed(&layer, linux_dir));

    /* App layer is extracted, never skipped via linux\ placement. */
    strcpy_s(layer.kind, sizeof(layer.kind), "app");
    CHECK(!ar_layer_already_placed(&layer, linux_dir));
}

static void test_installed_tsv_keyed_atomic_and_verify(const wchar_t *root) {
    wchar_t dir[MAX_PATH * 2], state[MAX_PATH * 2], linux_dir[MAX_PATH * 2], tsv[MAX_PATH * 2];
    ar_path_join(dir, ARRAYSIZE(dir), root, L"tsv_install");
    ar_path_join(state, ARRAYSIZE(state), dir, L".ar-setup");
    ar_path_join(linux_dir, ARRAYSIZE(linux_dir), dir, L"linux");
    CHECK(ar_ensure_directory(state) && ar_ensure_directory(linux_dir));
    ar_path_join(tsv, ARRAYSIZE(tsv), state, L"installed.tsv");

    /* Loading absent installed.tsv succeeds with 0 entries. */
    ar_installed_table table = {0};
    CHECK(ar_installed_load(tsv, &table) == 0 && table.count == 0);

    const char *v1 = "base-v1-contents";
    const char *v2 = "base-v2-updated-contents";
    const char *vllm_v1 = "vllm-v1";
    const char *vllm_v2 = "vllm-v2-new";
    char sha_v1[AR_SHA256_HEX], sha_v2[AR_SHA256_HEX], sha_vllm1[AR_SHA256_HEX], sha_vllm2[AR_SHA256_HEX];
    char sha_app1[AR_SHA256_HEX], sha_app2[AR_SHA256_HEX];
    CHECK(ar_sha256_buffer(v1, strlen(v1), sha_v1));
    CHECK(ar_sha256_buffer(v2, strlen(v2), sha_v2));
    CHECK(ar_sha256_buffer(vllm_v1, strlen(vllm_v1), sha_vllm1));
    CHECK(ar_sha256_buffer(vllm_v2, strlen(vllm_v2), sha_vllm2));
    CHECK(ar_sha256_buffer("app1", 4, sha_app1));
    CHECK(ar_sha256_buffer("app2", 4, sha_app2));

    wchar_t base_path[MAX_PATH * 2], vllm1_path[MAX_PATH * 2], vllm2_path[MAX_PATH * 2];
    ar_path_join(base_path, ARRAYSIZE(base_path), linux_dir, L"rootfs.tar.gz");
    ar_path_join(vllm1_path, ARRAYSIZE(vllm1_path), linux_dir, L"vllm-1.tar.xz");
    ar_path_join(vllm2_path, ARRAYSIZE(vllm2_path), linux_dir, L"vllm-2.tar.xz");
    CHECK(write_bytes(base_path, v1, strlen(v1)));
    CHECK(write_bytes(vllm1_path, vllm_v1, strlen(vllm_v1)));

    CHECK(ar_installed_upsert(&table, "app", sha_app1, "extracted") == 0);
    CHECK(ar_installed_upsert(&table, "base", sha_v1, "linux\\rootfs.tar.gz") == 0);
    CHECK(ar_installed_upsert(&table, "vllm", sha_vllm1, "linux\\vllm-1.tar.xz") == 0);
    CHECK(ar_installed_save_atomic(tsv, &table) == 0);
    ar_installed_free(&table);

    /* Ensure no stray .tmp file remains after atomic save. */
    wchar_t tmp_path[MAX_PATH * 2 + 64];
    _snwprintf_s(tmp_path, ARRAYSIZE(tmp_path), _TRUNCATE, L"%ls.tmp.%lu", tsv, (unsigned long)GetCurrentProcessId());
    CHECK(GetFileAttributesW(tmp_path) == INVALID_FILE_ATTRIBUTES);

    int checked = 0, problems = 0;
    CHECK(ar_verify_installed(dir, tsv, &checked, &problems) == 0 && checked == 2 && problems == 0);

    /* Update app, base (same filename, new hash), and vllm (new filename + hash). */
    CHECK(write_bytes(base_path, v2, strlen(v2)));
    DeleteFileW(vllm1_path);
    CHECK(write_bytes(vllm2_path, vllm_v2, strlen(vllm_v2)));

    CHECK(ar_installed_load(tsv, &table) == 0 && table.count == 3);
    CHECK(ar_installed_upsert(&table, "app", sha_app2, "extracted") == 0);
    CHECK(ar_installed_upsert(&table, "base", sha_v2, "linux\\rootfs.tar.gz") == 0);
    CHECK(ar_installed_upsert(&table, "vllm", sha_vllm2, "linux\\vllm-2.tar.xz") == 0);
    CHECK(table.count == 3);
    CHECK(ar_installed_save_atomic(tsv, &table) == 0);
    ar_installed_free(&table);

    /* Reload and confirm no superseded rows remain and verify succeeds. */
    CHECK(ar_installed_load(tsv, &table) == 0 && table.count == 3);
    CHECK(strcmp(table.entries[0].id, "app") == 0 && strcmp(table.entries[0].sha256, sha_app2) == 0);
    CHECK(strcmp(table.entries[1].id, "base") == 0 && strcmp(table.entries[1].sha256, sha_v2) == 0);
    CHECK(strcmp(table.entries[2].id, "vllm") == 0
          && strcmp(table.entries[2].sha256, sha_vllm2) == 0
          && strcmp(table.entries[2].place, "linux\\vllm-2.tar.xz") == 0);
    ar_installed_free(&table);
    CHECK(ar_verify_installed(dir, tsv, &checked, &problems) == 0 && checked == 2 && problems == 0);

    /* Legacy append-duplicated installed.tsv self-heals on load + atomic save. */
    char legacy[1024];
    snprintf(legacy, sizeof(legacy),
             "base\t%s\tlinux\\rootfs.tar.gz\n"
             "base\t%s\tlinux\\rootfs.tar.gz\n",
             sha_v1, sha_v2);
    CHECK(write_bytes(tsv, legacy, strlen(legacy)));
    CHECK(ar_installed_load(tsv, &table) == 0 && table.count == 1
          && strcmp(table.entries[0].sha256, sha_v2) == 0);
    CHECK(ar_installed_save_atomic(tsv, &table) == 0);
    ar_installed_free(&table);
    CHECK(ar_verify_installed(dir, tsv, &checked, &problems) == 0 && checked == 1 && problems == 0);

    /* Tampering with the placed file is still caught by verify. */
    CHECK(write_bytes(base_path, "tampered", 8));
    CHECK(ar_verify_installed(dir, tsv, &checked, &problems) != 0 && checked == 1 && problems == 1);
}

/* --- End-to-end loopback HTTP integration test against AgentRockoSetup.exe --- */
typedef struct {
    SOCKET listen_sock;
    volatile LONG stop;
    char index_body[2048];
    const char *part_path;
    const char *part_body;
    int index_hits;
    int part_hits;
    int double_slash_hits;
} mock_server;

static unsigned __stdcall serve_loop(void *arg) {
    mock_server *s = (mock_server *)arg;
    while (!InterlockedCompareExchange(&s->stop, 0, 0)) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(s->listen_sock, &rfds);
        struct timeval tv = {0, 50000};
        if (select(0, &rfds, NULL, NULL, &tv) <= 0) continue;
        SOCKET client = accept(s->listen_sock, NULL, NULL);
        if (client == INVALID_SOCKET) continue;
        char req[2048] = "";
        int n = recv(client, req, (int)sizeof(req) - 1, 0);
        if (n > 0) {
            req[n] = '\0';
            char path[512] = "";
            if (sscanf_s(req, "GET %511s ", path, (unsigned)sizeof(path)) == 1) {
                if (strstr(path, "//") != NULL) s->double_slash_hits++;
                const char *body = NULL;
                if (strcmp(path, "/rel/release.index") == 0) {
                    s->index_hits++;
                    body = s->index_body;
                } else if (s->part_path && strcmp(path, s->part_path) == 0) {
                    s->part_hits++;
                    body = s->part_body;
                }
                char header[256];
                if (body) {
                    size_t blen = strlen(body);
                    int hlen = snprintf(header, sizeof(header),
                                        "HTTP/1.1 200 OK\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n", blen);
                    send(client, header, hlen, 0);
                    send(client, body, (int)blen, 0);
                } else {
                    const char *not_found = "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                    send(client, not_found, (int)strlen(not_found), 0);
                }
            }
        }
        closesocket(client);
    }
    return 0;
}

static void test_cli_end_to_end(const wchar_t *exe_path, const wchar_t *root) {
    /* Only run full `install` CLI check when this host passes WSL prerequisites. */
    ar_checks checks;
    ar_run_checks(root, &checks);
    int host_ready = checks.build >= AR_WSL2_MINIMUM_BUILD
        && (checks.virtualization_firmware || checks.hypervisor_present)
        && checks.wsl_executable && checks.wsl_service;
    if (!host_ready) {
        printf("setup_bootstrap_test: skipping live install CLI test (host lacks WSL/virtualization)\n");
        return;
    }

    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        CHECK(0);
        return;
    }
    mock_server srv;
    memset(&srv, 0, sizeof(srv));
    srv.listen_sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    CHECK(srv.listen_sock != INVALID_SOCKET);
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    CHECK(bind(srv.listen_sock, (struct sockaddr *)&addr, sizeof(addr)) == 0);
    int addr_len = (int)sizeof(addr);
    CHECK(getsockname(srv.listen_sock, (struct sockaddr *)&addr, &addr_len) == 0);
    unsigned short port = ntohs(addr.sin_port);
    CHECK(listen(srv.listen_sock, 8) == 0);

    const char *v1_body = "mock-rootfs-payload-version-one";
    const char *v2_body = "mock-rootfs-payload-version-two-updated";
    char v1_sha[AR_SHA256_HEX], v2_sha[AR_SHA256_HEX];
    CHECK(ar_sha256_buffer(v1_body, strlen(v1_body), v1_sha));
    CHECK(ar_sha256_buffer(v2_body, strlen(v2_body), v2_sha));

    snprintf(srv.index_body, sizeof(srv.index_body),
             "format\t1\nrelease\tar-test-v1\n"
             "layer\tbase\trootfs-base\tstartup\trootfs.tar.gz\t%zu\t%s\t-\n"
             "part\tbase\tbase-v1.part000\t%zu\t%s\n",
             strlen(v1_body), v1_sha, strlen(v1_body), v1_sha);
    srv.part_path = "/rel/base-v1.part000";
    srv.part_body = v1_body;

    HANDLE thread = (HANDLE)_beginthreadex(NULL, 0, serve_loop, &srv, 0, NULL);
    CHECK(thread != NULL);

    /* 1. Install into a non-existent nested --dir with trailing slashes on --source. */
    wchar_t target[MAX_PATH * 2], cmd[MAX_PATH * 4];
    _snwprintf_s(target, ARRAYSIZE(target), _TRUNCATE, L"%ls\\e2e_parent\\e2e_nested\\install", root);
    _snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE,
                 L"\"%ls\" install --source http://127.0.0.1:%u/rel/// --allow-http-localhost --dir \"%ls\"",
                 exe_path, (unsigned)port, target);
    DWORD code = 99;
    CHECK(ar_run_process(cmd, root, &code) && code == 0);
    CHECK(srv.double_slash_hits == 0);
    CHECK(srv.index_hits == 1 && srv.part_hits == 1);

    /* Verify succeeds after initial install. */
    _snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE, L"\"%ls\" verify --dir \"%ls\"", exe_path, target);
    CHECK(ar_run_process(cmd, root, &code) && code == 0);

    /* 2. Resume / re-run same release: linux\rootfs.tar.gz already matches, so 0 part downloads! */
    _snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE,
                 L"\"%ls\" install --source http://127.0.0.1:%u/rel/ --allow-http-localhost --dir \"%ls\"",
                 exe_path, (unsigned)port, target);
    CHECK(ar_run_process(cmd, root, &code) && code == 0);
    CHECK(srv.double_slash_hits == 0);
    CHECK(srv.index_hits == 2 && srv.part_hits == 1);

    /* 3. Update to v2: replaces superseded row in installed.tsv so verify still passes! */
    snprintf(srv.index_body, sizeof(srv.index_body),
             "format\t1\nrelease\tar-test-v2\n"
             "layer\tbase\trootfs-base\tstartup\trootfs.tar.gz\t%zu\t%s\t-\n"
             "part\tbase\tbase-v2.part000\t%zu\t%s\n",
             strlen(v2_body), v2_sha, strlen(v2_body), v2_sha);
    srv.part_path = "/rel/base-v2.part000";
    srv.part_body = v2_body;
    _snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE,
                 L"\"%ls\" install --source http://127.0.0.1:%u/rel/ --allow-http-localhost --dir \"%ls\"",
                 exe_path, (unsigned)port, target);
    CHECK(ar_run_process(cmd, root, &code) && code == 0);
    CHECK(srv.double_slash_hits == 0);
    CHECK(srv.index_hits == 3 && srv.part_hits == 2);

    /* installed.tsv must contain only the v2 row for base, never the superseded v1 hash. */
    wchar_t tsv_path[MAX_PATH * 2];
    _snwprintf_s(tsv_path, ARRAYSIZE(tsv_path), _TRUNCATE, L"%ls\\.ar-setup\\installed.tsv", target);
    char *tsv_text = read_text_file(tsv_path);
    CHECK(tsv_text != NULL);
    if (tsv_text) {
        CHECK(strstr(tsv_text, v2_sha) != NULL);
        CHECK(strstr(tsv_text, v1_sha) == NULL);
        free(tsv_text);
    }

    _snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE, L"\"%ls\" verify --dir \"%ls\"", exe_path, target);
    CHECK(ar_run_process(cmd, root, &code) && code == 0);

    InterlockedExchange(&srv.stop, 1);
    if (thread) {
        WaitForSingleObject(thread, 5000);
        CloseHandle(thread);
    }
    closesocket(srv.listen_sock);
    WSACleanup();
}

int wmain(int argc, wchar_t **argv) {
    wchar_t root[MAX_PATH * 2];
    if (!make_temp_root(root, ARRAYSIZE(root))) {
        fprintf(stderr, "FAIL: could not create temp root\n");
        return 1;
    }

    test_parent_and_ensure_directory(root);
    test_free_space_ancestor_walk(root);
    test_source_url_trailing_slashes();
    test_layer_already_placed(root);
    test_installed_tsv_keyed_atomic_and_verify(root);
    if (argc > 1 && argv[1] && argv[1][0]) {
        test_cli_end_to_end(argv[1], root);
    }

    remove_tree(root);
    if (failures == 0) printf("setup_bootstrap_test: all checks passed\n");
    return failures ? 1 : 0;
}
