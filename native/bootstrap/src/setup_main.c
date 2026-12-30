/* Agent Rocko portable setup: one file that lays out a self-contained AR folder.
 *
 *   AgentRockoSetup.exe check   [--dir DIR]
 *   AgentRockoSetup.exe install --source URL [--index-sha256 HEX] [--dir DIR]
 *                               [--layers a,b | --all] [--install-wsl]
 *   AgentRockoSetup.exe verify  [--dir DIR]
 *
 * DIR defaults to the folder holding this exe. Everything is written inside DIR:
 *   DIR\.ar-setup\release.index      verified copy of the release description
 *   DIR\.ar-setup\downloads\         resumable parts and joined layer archives
 *   DIR\.ar-setup\installed.tsv      layer id, sha256, placement
 *   app layer      -> extracted into DIR with the Windows built-in tar.exe
 *   rootfs layers  -> DIR\linux\<file>, where the AR guardian imports them into WSL
 *
 * An app layer may be embedded in this exe (see release_manifest.py embed), so the
 * Windows-side application needs no network at all. System changes (installing WSL)
 * happen only with --install-wsl, through the normal Windows elevation prompt.
 */
#include "setup.h"

#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define TRAILER_MAGIC "ARSETUP1"
#define TRAILER_BYTES (8 + 8 + 8 + 64 + AR_NAME_MAX)
#define INDEX_LIMIT (1u << 20)

typedef struct {
    wchar_t dir[MAX_PATH * 2];
    wchar_t source[4096];
    int has_source;
    const char *index_sha256;
    const char *layers;
    int all;
    int install_wsl;
    int allow_http_localhost;
} options;

static int make_layout(const wchar_t *dir, wchar_t *state, wchar_t *downloads, wchar_t *linux_dir) {
    ar_path_join(state, MAX_PATH * 2, dir, L".ar-setup");
    ar_path_join(downloads, MAX_PATH * 2, state, L"downloads");
    ar_path_join(linux_dir, MAX_PATH * 2, dir, L"linux");
    return ar_ensure_directory(dir) && ar_ensure_directory(state) && ar_ensure_directory(downloads)
        && ar_ensure_directory(linux_dir);
}

/* Reads a payload appended to this exe: [bytes][magic][offset][size][sha256][name]. */
static int extract_embedded(const wchar_t *downloads, char *name_out, char *sha_out) {
    wchar_t self[MAX_PATH * 2];
    if (!GetModuleFileNameW(NULL, self, ARRAYSIZE(self))) return 0;
    HANDLE exe = CreateFileW(self, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (exe == INVALID_HANDLE_VALUE) return 0;
    LARGE_INTEGER size, position;
    unsigned char trailer[TRAILER_BYTES];
    DWORD read = 0;
    int found = GetFileSizeEx(exe, &size) && size.QuadPart > TRAILER_BYTES;
    if (found) {
        position.QuadPart = size.QuadPart - TRAILER_BYTES;
        found = SetFilePointerEx(exe, position, NULL, FILE_BEGIN)
            && ReadFile(exe, trailer, TRAILER_BYTES, &read, NULL) && read == TRAILER_BYTES
            && memcmp(trailer, TRAILER_MAGIC, 8) == 0;
    }
    uint64_t offset = 0, length = 0;
    if (found) {
        memcpy(&offset, trailer + 8, 8);
        memcpy(&length, trailer + 16, 8);
        memcpy(sha_out, trailer + 24, 64);
        sha_out[64] = '\0';
        memcpy(name_out, trailer + 88, AR_NAME_MAX);
        name_out[AR_NAME_MAX - 1] = '\0';
        uint64_t total_size = (uint64_t)size.QuadPart;
        found = ar_is_sha256_hex(sha_out) && ar_is_safe_name(name_out)
            && offset <= total_size && length <= total_size - offset
            && total_size - offset - length == TRAILER_BYTES;
    }
    if (!found) {
        CloseHandle(exe);
        return 0;
    }
    wchar_t *wide_name = ar_widen(name_out), target[MAX_PATH * 2];
    ar_path_join(target, ARRAYSIZE(target), downloads, wide_name);
    free(wide_name);
    HANDLE out = CreateFileW(target, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    int ok = out != INVALID_HANDLE_VALUE;
    position.QuadPart = (LONGLONG)offset;
    ok = ok && SetFilePointerEx(exe, position, NULL, FILE_BEGIN);
    enum { CHUNK = 1 << 20 };
    char *buffer = (char *)malloc(CHUNK);
    uint64_t remaining = length;
    DWORD written = 0;
    while (ok && buffer && remaining > 0) {
        DWORD want = remaining < CHUNK ? (DWORD)remaining : CHUNK;
        ok = ReadFile(exe, buffer, want, &read, NULL) && read == want
            && WriteFile(out, buffer, read, &written, NULL) && written == read;
        remaining -= read;
    }
    free(buffer);
    if (out != INVALID_HANDLE_VALUE) CloseHandle(out);
    CloseHandle(exe);
    char actual[AR_SHA256_HEX];
    if (!ok || !ar_sha256_file(target, actual, NULL) || strcmp(actual, sha_out) != 0) {
        DeleteFileW(target);
        ar_fail("the embedded application payload is damaged; download the setup again");
        return -1;
    }
    return 1;
}

/* Windows tar.exe cannot take non-ASCII path arguments, so it runs inside the target folder
 * (the working directory is passed as UTF-16) and gets only the ASCII-safe relative path of
 * the verified archive under .ar-setup\downloads. */
static int extract_tar(const char *archive_name, const wchar_t *dir) {
    wchar_t system[MAX_PATH], tar[MAX_PATH], command[MAX_PATH * 3];
    if (!GetSystemDirectoryW(system, MAX_PATH)) return ar_fail("cannot locate the Windows system folder");
    ar_path_join(tar, MAX_PATH, system, L"tar.exe");
    if (GetFileAttributesW(tar) == INVALID_FILE_ATTRIBUTES)
        return ar_fail("Windows tar.exe is missing (Windows 10 1803 or later is required)");
    wchar_t *name = ar_widen(archive_name);
    if (!name) return ar_fail("invalid archive name");
    _snwprintf_s(command, ARRAYSIZE(command), _TRUNCATE, L"\"%ls\" -xf \".ar-setup\\downloads\\%ls\"", tar, name);
    free(name);
    DWORD code = 1;
    if (!ar_run_process(command, dir, &code) || code != 0) return ar_fail("extracting the application layer failed");
    return 0;
}

static int join_layer(const ar_index *index, const ar_layer *layer, const wchar_t *downloads, wchar_t *joined) {
    wchar_t *name = ar_widen(layer->file_name);
    ar_path_join(joined, MAX_PATH * 2, downloads, name);
    free(name);
    char actual[AR_SHA256_HEX];
    uint64_t size = 0;
    if (ar_sha256_file(joined, actual, &size) && size == layer->bytes && strcmp(actual, layer->sha256) == 0) return 0;
    HANDLE out = CreateFileW(joined, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) return ar_fail("cannot create %s", layer->file_name);
    enum { CHUNK = 1 << 20 };
    char *buffer = (char *)malloc(CHUNK);
    int ok = buffer != NULL;
    for (int p = 0; ok && p < index->part_count; p++) {
        if (strcmp(index->parts[p].layer, layer->id) != 0) continue;
        wchar_t *part_name = ar_widen(index->parts[p].file), part_path[MAX_PATH * 2];
        ar_path_join(part_path, ARRAYSIZE(part_path), downloads, part_name);
        free(part_name);
        HANDLE in = CreateFileW(part_path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, NULL);
        ok = in != INVALID_HANDLE_VALUE;
        DWORD read = 0, written = 0;
        while (ok) {
            BOOL got = ReadFile(in, buffer, CHUNK, &read, NULL);
            if (!got) {
                ok = 0;
                break;
            }
            if (read == 0) break;
            ok = WriteFile(out, buffer, read, &written, NULL) && written == read;
        }
        if (in != INVALID_HANDLE_VALUE) CloseHandle(in);
    }
    free(buffer);
    CloseHandle(out);
    if (!ok || !ar_sha256_file(joined, actual, &size) || size != layer->bytes || strcmp(actual, layer->sha256) != 0) {
        DeleteFileW(joined);
        return ar_fail("layer %s failed verification after joining", layer->id);
    }
    for (int p = 0; p < index->part_count; p++) {   /* parts are no longer needed */
        if (strcmp(index->parts[p].layer, layer->id) != 0) continue;
        wchar_t *part_name = ar_widen(index->parts[p].file), part_path[MAX_PATH * 2];
        ar_path_join(part_path, ARRAYSIZE(part_path), downloads, part_name);
        free(part_name);
        DeleteFileW(part_path);
    }
    return 0;
}

static int record_installed_layer(const ar_layer *layer, const wchar_t *installed_path, ar_installed_table *installed) {
    char place[256];
    if (strcmp(layer->kind, "app") == 0) {
        strcpy_s(place, sizeof(place), "extracted");
    } else {
        int written = snprintf(place, sizeof(place), "linux\\%s", layer->file_name);
        if (written <= 0 || (size_t)written >= sizeof(place)) return ar_fail("cannot record layer %s", layer->id);
    }
    if (ar_installed_upsert(installed, layer->id, layer->sha256, place) != 0) {
        return ar_fail("cannot record installed layers");
    }
    return ar_installed_save_atomic(installed_path, installed);
}

static int place_layer(const ar_layer *layer, const wchar_t *joined, const wchar_t *dir, const wchar_t *linux_dir,
                       const wchar_t *installed_path, ar_installed_table *installed) {
    if (strcmp(layer->kind, "app") == 0) {
        if (extract_tar(layer->file_name, dir)) return 1;
        DeleteFileW(joined);
        return record_installed_layer(layer, installed_path, installed);
    }
    wchar_t *name = ar_widen(layer->file_name), target[MAX_PATH * 2];
    if (!name || !ar_path_join(target, ARRAYSIZE(target), linux_dir, name)) {
        free(name);
        return ar_fail("cannot place layer %s", layer->id);
    }
    free(name);
    if (!MoveFileExW(joined, target, MOVEFILE_REPLACE_EXISTING | MOVEFILE_COPY_ALLOWED | MOVEFILE_WRITE_THROUGH))
        return ar_fail("cannot place layer %s", layer->id);
    return record_installed_layer(layer, installed_path, installed);
}

static int install_wsl(void) {
    ar_log("Installing WSL requires administrator approval and may need a restart.");
    wchar_t system[MAX_PATH], wsl[MAX_PATH];
    if (!GetSystemDirectoryW(system, MAX_PATH) || !ar_path_join(wsl, MAX_PATH, system, L"wsl.exe"))
        return ar_fail("cannot locate System32\\wsl.exe");
    SHELLEXECUTEINFOW info = {sizeof(info)};
    info.fMask = SEE_MASK_NOCLOSEPROCESS;
    info.lpVerb = L"runas";
    info.lpFile = wsl;
    info.lpDirectory = system;
    info.lpParameters = L"--install --no-distribution";
    info.nShow = SW_SHOWNORMAL;
    if (!ShellExecuteExW(&info)) return ar_fail("WSL installation was not started (declined or unavailable)");
    if (!info.hProcess) return ar_fail("WSL installation did not return a process handle");
    WaitForSingleObject(info.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(info.hProcess, &code);
    CloseHandle(info.hProcess);
    if (code != 0) return ar_fail("WSL installation reported an error (%lu); restart Windows and run setup again", code);
    ar_log("WSL installed. If Windows asks for a restart, restart and run setup again.");
    return 0;
}

static int command_install(const options *opt) {
    ar_checks checks;
    ar_run_checks(opt->dir, &checks);
    int blocking = ar_print_checks(&checks);
    int hard_blocking = checks.build < AR_WSL2_MINIMUM_BUILD
        || !(checks.virtualization_firmware || checks.hypervisor_present);
    if (hard_blocking) {
        return ar_fail("this computer cannot run Agent Rocko until the items above are resolved");
    }
    if (!(checks.wsl_executable && checks.wsl_service)) {
        if (!opt->install_wsl) {
            ar_log("Run again with --install-wsl to let setup install WSL, or install it yourself.");
            return 2;
        }
        if (install_wsl()) return 1;
    } else if (blocking) {
        return ar_fail("this computer cannot run Agent Rocko until the items above are resolved");
    }
    wchar_t state[MAX_PATH * 2], downloads[MAX_PATH * 2], linux_dir[MAX_PATH * 2];
    if (!make_layout(opt->dir, state, downloads, linux_dir)) return ar_fail("cannot create the Agent Rocko folder layout");

    char *text = NULL;
    size_t size = 0;
    wchar_t index_url[4096];
    if (!ar_url_join(index_url, ARRAYSIZE(index_url), opt->source, L"release.index"))
        return ar_fail("invalid --source URL");
    ar_http_options http = {opt->allow_http_localhost, 5};
    if (ar_http_get_small(index_url, &http, &text, &size, INDEX_LIMIT)) return 1;
    char digest[AR_SHA256_HEX];
    if (!ar_sha256_buffer(text, size, digest)) return ar_fail("cannot hash the release index");
    if (opt->index_sha256 && strcmp(digest, opt->index_sha256) != 0) {
        free(text);
        return ar_fail("release index does not match the expected SHA-256; the source may be tampered with");
    }
    static ar_index index;
    if (ar_index_parse(text, size, &index)) {
        free(text);
        return 1;
    }
    wchar_t saved_index[MAX_PATH * 2];
    ar_path_join(saved_index, ARRAYSIZE(saved_index), state, L"release.index");
    FILE *saved = _wfopen(saved_index, L"wb");
    if (saved) {
        fwrite(text, 1, size, saved);
        fclose(saved);
    }
    free(text);
    if (ar_index_select(&index, opt->layers, 1, opt->all)) return 1;

    int already_placed[AR_MAX_LAYERS] = {0};
    uint64_t needed = 0;
    for (int i = 0; i < index.layer_count; i++) {
        if (!index.layers[i].selected) continue;
        if (ar_layer_already_placed(&index.layers[i], linux_dir)) {
            already_placed[i] = 1;
            continue;
        }
        if (index.layers[i].bytes > UINT64_MAX / 2)
            return ar_fail("layer %s size exceeds supported bounds", index.layers[i].id);
        uint64_t layer_need = index.layers[i].bytes * 2;  /* archive + extracted/joined */
        if (layer_need > UINT64_MAX - needed)
            return ar_fail("total required disk space overflows supported bounds");
        needed += layer_need;
    }
    if (checks.free_bytes && needed > checks.free_bytes)
        return ar_fail("not enough free space: about %.1f GiB needed", needed / 1073741824.0);

    char embedded_name[AR_NAME_MAX] = "", embedded_sha[AR_SHA256_HEX] = "";
    int embedded = extract_embedded(downloads, embedded_name, embedded_sha);
    if (embedded < 0) return 1;

    wchar_t installed_path[MAX_PATH * 2];
    ar_path_join(installed_path, ARRAYSIZE(installed_path), state, L"installed.tsv");
    ar_installed_table installed = {0};
    if (ar_installed_load(installed_path, &installed)) return 1;
    int result = 0;
    ar_log("Release %s", index.release_id);
    for (int i = 0; i < index.layer_count && !result; i++) {
        ar_layer *layer = &index.layers[i];
        if (!layer->selected) continue;
        if (already_placed[i]) {
            ar_log("Layer %s (%s, %.1f MiB) - already installed", layer->id, layer->kind, layer->bytes / 1048576.0);
            result = record_installed_layer(layer, installed_path, &installed);
            continue;
        }
        int from_exe = embedded == 1 && strcmp(embedded_name, layer->file_name) == 0
            && strcmp(embedded_sha, layer->sha256) == 0;
        ar_log("Layer %s (%s, %.1f MiB)%s", layer->id, layer->kind, layer->bytes / 1048576.0,
               from_exe ? " - from this setup file" : "");
        if (!from_exe) {
            for (int p = 0; p < index.part_count && !result; p++) {
                ar_part *part = &index.parts[p];
                if (strcmp(part->layer, layer->id) != 0) continue;
                wchar_t *name = ar_widen(part->file), url[4096], destination[MAX_PATH * 2];
                if (!name || !ar_url_join(url, ARRAYSIZE(url), opt->source, name)
                    || !ar_path_join(destination, ARRAYSIZE(destination), downloads, name)) {
                    free(name);
                    result = ar_fail("invalid part path or URL for layer %s", layer->id);
                    break;
                }
                free(name);
                result = ar_http_download(url, destination, part->bytes, part->sha256, &http);
            }
        }
        wchar_t joined[MAX_PATH * 2];
        if (!result) result = from_exe ? 0 : join_layer(&index, layer, downloads, joined);
        if (!result && from_exe) {
            wchar_t *name = ar_widen(layer->file_name);
            if (!name || !ar_path_join(joined, ARRAYSIZE(joined), downloads, name)) {
                free(name);
                result = ar_fail("invalid embedded layer path for %s", layer->id);
            } else {
                free(name);
            }
        }
        if (!result) result = place_layer(layer, joined, opt->dir, linux_dir, installed_path, &installed);
    }
    ar_installed_free(&installed);
    if (result) return result;
    ar_log("Setup complete. Start AgentRocko.exe in %s", "the Agent Rocko folder");
    return 0;
}

static int command_verify(const options *opt) {
    wchar_t state[MAX_PATH * 2], downloads[MAX_PATH * 2], linux_dir[MAX_PATH * 2];
    if (!make_layout(opt->dir, state, downloads, linux_dir)) return ar_fail("Agent Rocko folder layout is missing");
    wchar_t installed_path[MAX_PATH * 2];
    ar_path_join(installed_path, ARRAYSIZE(installed_path), state, L"installed.tsv");
    return ar_verify_installed(opt->dir, installed_path, NULL, NULL);
}

static int parse(int argc, wchar_t **argv, options *opt, const wchar_t **command) {
    memset(opt, 0, sizeof(*opt));
    *command = argc > 1 ? argv[1] : L"check";
    if (!ar_exe_directory(opt->dir, ARRAYSIZE(opt->dir))) return ar_fail("cannot locate this program's folder");
    static char sha[AR_SHA256_HEX], layers[512];
    for (int i = 2; i < argc; i++) {
        const wchar_t *arg = argv[i];
        const wchar_t *value = i + 1 < argc ? argv[i + 1] : NULL;
        if (wcscmp(arg, L"--dir") == 0 && value) {
            if (!GetFullPathNameW(value, ARRAYSIZE(opt->dir), opt->dir, NULL)) return ar_fail("invalid --dir");
            i++;
        } else if (wcscmp(arg, L"--source") == 0 && value) {
            if (wcslen(value) >= ARRAYSIZE(opt->source)) return ar_fail("invalid --source URL");
            wcscpy_s(opt->source, ARRAYSIZE(opt->source), value);
            ar_trim_trailing_slashes(opt->source);
            if (!opt->source[0]) return ar_fail("invalid --source URL");
            opt->has_source = 1;
            i++;
        } else if (wcscmp(arg, L"--index-sha256") == 0 && value) {
            WideCharToMultiByte(CP_UTF8, 0, value, -1, sha, sizeof(sha), NULL, NULL);
            if (!ar_is_sha256_hex(sha)) return ar_fail("--index-sha256 must be 64 lowercase hex digits");
            opt->index_sha256 = sha;
            i++;
        } else if (wcscmp(arg, L"--layers") == 0 && value) {
            WideCharToMultiByte(CP_UTF8, 0, value, -1, layers, sizeof(layers), NULL, NULL);
            opt->layers = layers;
            i++;
        } else if (wcscmp(arg, L"--all") == 0) {
            opt->all = 1;
        } else if (wcscmp(arg, L"--install-wsl") == 0) {
            opt->install_wsl = 1;
        } else if (wcscmp(arg, L"--allow-http-localhost") == 0) {
            opt->allow_http_localhost = 1;
        } else {
            return ar_fail("unknown option; see the header of setup_main.c for usage");
        }
    }
    return 0;
}

int wmain(int argc, wchar_t **argv) {
    SetConsoleOutputCP(CP_UTF8);
    options opt;
    const wchar_t *command;
    if (parse(argc, argv, &opt, &command)) return 1;
    if (wcscmp(command, L"check") == 0) {
        ar_checks checks;
        ar_run_checks(opt.dir, &checks);
        return ar_print_checks(&checks) ? 2 : 0;
    }
    if (wcscmp(command, L"install") == 0) {
        if (!opt.has_source) return ar_fail("install needs --source URL (the release folder)");
        return command_install(&opt);
    }
    if (wcscmp(command, L"verify") == 0) return command_verify(&opt);
    return ar_fail("unknown command; use check, install or verify");
}
