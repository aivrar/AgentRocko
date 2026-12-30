/* Read-only machine checks. Nothing here starts WSL, a VM or any installer. */
#include "setup.h"

#include <intrin.h>
#include <stdio.h>
#include <string.h>

#ifndef PF_VIRT_FIRMWARE_ENABLED
#define PF_VIRT_FIRMWARE_ENABLED 21
#endif

typedef LONG(WINAPI *rtl_get_version)(OSVERSIONINFOW *);

static void windows_version(ar_checks *checks) {
    OSVERSIONINFOW info = {sizeof(info)};
    rtl_get_version get = (rtl_get_version)(void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion");
    if (get && get(&info) == 0) {
        checks->major = info.dwMajorVersion;
        checks->minor = info.dwMinorVersion;
        checks->build = info.dwBuildNumber;
    }
}

static int key_exists(HKEY root, const wchar_t *path) {
    HKEY key;
    if (RegOpenKeyExW(root, path, 0, KEY_READ, &key) != ERROR_SUCCESS) return 0;
    RegCloseKey(key);
    return 1;
}

static int webview2_version(HKEY root, const wchar_t *path, char *out, size_t capacity) {
    wchar_t value[64] = L"";
    DWORD size = sizeof(value);
    if (RegGetValueW(root, path, L"pv", RRF_RT_REG_SZ, NULL, value, &size) != ERROR_SUCCESS) return 0;
    if (!value[0] || wcscmp(value, L"0.0.0.0") == 0) return 0;
    WideCharToMultiByte(CP_UTF8, 0, value, -1, out, (int)capacity, NULL, NULL);
    return 1;
}

int ar_free_space_bytes(const wchar_t *target_dir, ULONGLONG *free_bytes) {
    if (!target_dir || !*target_dir || !free_bytes) return 0;
    *free_bytes = 0;
    wchar_t probe[MAX_PATH * 4];
    DWORD full_len = GetFullPathNameW(target_dir, ARRAYSIZE(probe), probe, NULL);
    if (full_len == 0 || full_len >= ARRAYSIZE(probe)) {
        if (wcslen(target_dir) >= ARRAYSIZE(probe)) return 0;
        wcscpy_s(probe, ARRAYSIZE(probe), target_dir);
    }
    for (;;) {
        DWORD attributes = GetFileAttributesW(probe);
        if (attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY)) {
            ULARGE_INTEGER available;
            if (GetDiskFreeSpaceExW(probe, &available, NULL, NULL)) {
                *free_bytes = available.QuadPart;
                return 1;
            }
            return 0;
        }
        if (!ar_parent_directory(probe, probe, ARRAYSIZE(probe))) return 0;
    }
}

void ar_run_checks(const wchar_t *target_dir, ar_checks *checks) {
    memset(checks, 0, sizeof(*checks));
    windows_version(checks);
    wchar_t system[MAX_PATH], wsl[MAX_PATH];
    if (GetSystemDirectoryW(system, MAX_PATH)) {
        ar_path_join(wsl, MAX_PATH, system, L"wsl.exe");
        checks->wsl_executable = GetFileAttributesW(wsl) != INVALID_FILE_ATTRIBUTES;
    }
    /* Inbox WSL uses LxssManager; the Store/MSI WSL 2 package adds WSLService. */
    checks->wsl_service = key_exists(HKEY_LOCAL_MACHINE, L"SYSTEM\\CurrentControlSet\\Services\\WSLService")
        || key_exists(HKEY_LOCAL_MACHINE, L"SYSTEM\\CurrentControlSet\\Services\\LxssManager");
    HKEY lxss;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Lxss", 0, KEY_READ, &lxss) == ERROR_SUCCESS) {
        DWORD subkeys = 0;
        RegQueryInfoKeyW(lxss, NULL, NULL, NULL, &subkeys, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
        checks->registered_distros = (int)subkeys;
        RegCloseKey(lxss);
    }
    int cpu[4] = {0};
    __cpuid(cpu, 1);
    checks->hypervisor_present = (cpu[2] >> 31) & 1;   /* already running under Hyper-V/WSL 2 */
    checks->virtualization_firmware = IsProcessorFeaturePresent(PF_VIRT_FIRMWARE_ENABLED) ? 1 : 0;
    static const wchar_t *client = L"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    wchar_t path[256];
    _snwprintf_s(path, ARRAYSIZE(path), _TRUNCATE, L"SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\%ls", client);
    checks->webview2_runtime = webview2_version(HKEY_LOCAL_MACHINE, path, checks->webview2_version, sizeof(checks->webview2_version));
    if (!checks->webview2_runtime) {
        _snwprintf_s(path, ARRAYSIZE(path), _TRUNCATE, L"Software\\Microsoft\\EdgeUpdate\\Clients\\%ls", client);
        checks->webview2_runtime = webview2_version(HKEY_CURRENT_USER, path, checks->webview2_version, sizeof(checks->webview2_version));
    }
    ar_free_space_bytes(target_dir, &checks->free_bytes);
}

int ar_print_checks(const ar_checks *c) {
    int blocking = 0;
    ar_log("Windows %lu.%lu build %lu: %s", c->major, c->minor, c->build,
           c->build >= AR_WSL2_MINIMUM_BUILD ? "supported" : "too old for WSL 2 (needs build 19041 or later)");
    blocking |= c->build < AR_WSL2_MINIMUM_BUILD;
    int virtualization = c->virtualization_firmware || c->hypervisor_present;
    ar_log("Virtualization: %s", virtualization ? "enabled"
           : "not detected - enable Intel VT-x / AMD-V (SVM) in the BIOS/UEFI settings");
    blocking |= !virtualization;
    if (c->wsl_executable && c->wsl_service) {
        ar_log("WSL: installed (%d distribution%s registered for this user)", c->registered_distros,
               c->registered_distros == 1 ? "" : "s");
    } else {
        ar_log("WSL: not installed - setup can install it with your permission (administrator prompt, may need a restart)");
        blocking = 1;
    }
    ar_log("WebView2 runtime: %s", c->webview2_runtime ? c->webview2_version
           : "not found - setup can place a private copy in the Agent Rocko folder");
    ar_log("Free space in target folder: %.1f GiB", c->free_bytes / 1073741824.0);
    return blocking;
}
