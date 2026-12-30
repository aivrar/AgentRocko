/* Agent Rocko portable setup bootstrapper - shared declarations. */
#ifndef AR_SETUP_H
#define AR_SETUP_H

#include <windows.h>
#include <stddef.h>
#include <stdint.h>

#define AR_SHA256_HEX 65            /* 64 hex digits + NUL */
#define AR_MAX_LAYERS 32
#define AR_MAX_PARTS 512
#define AR_NAME_MAX 96

typedef struct {
    char layer[AR_NAME_MAX];
    char file[AR_NAME_MAX];
    uint64_t bytes;
    char sha256[AR_SHA256_HEX];
} ar_part;

typedef struct {
    char id[AR_NAME_MAX];
    char kind[32];
    char install[16];               /* startup | background | on-demand | never */
    char file_name[AR_NAME_MAX];
    uint64_t bytes;
    char sha256[AR_SHA256_HEX];
    char requires[256];             /* '+'-separated layer ids, or "-" */
    int selected;
} ar_layer;

typedef struct {
    char release_id[AR_NAME_MAX];
    int layer_count;
    ar_layer layers[AR_MAX_LAYERS];
    int part_count;
    ar_part parts[AR_MAX_PARTS];
} ar_index;

/* setup_util.c */
void ar_log(const char *format, ...);
int ar_fail(const char *format, ...);
wchar_t *ar_widen(const char *utf8);                  /* caller frees */
char *ar_narrow(const wchar_t *wide);                 /* caller frees */
int ar_sha256_file(const wchar_t *path, char out_hex[AR_SHA256_HEX], uint64_t *size);
int ar_sha256_buffer(const void *data, size_t size, char out_hex[AR_SHA256_HEX]);
int ar_is_sha256_hex(const char *text);
int ar_is_safe_name(const char *name);
int ar_path_join(wchar_t *out, size_t capacity, const wchar_t *dir, const wchar_t *name);
int ar_parent_directory(const wchar_t *path, wchar_t *out, size_t capacity);
int ar_ensure_directory(const wchar_t *path);
void ar_trim_trailing_slashes(wchar_t *text);
int ar_url_join(wchar_t *out, size_t capacity, const wchar_t *base, const wchar_t *leaf);
int ar_exe_directory(wchar_t *out, size_t capacity);
int ar_run_process(const wchar_t *command_line, const wchar_t *working_dir, DWORD *exit_code);
int ar_layer_already_placed(const ar_layer *layer, const wchar_t *linux_dir);

typedef struct {
    char id[AR_NAME_MAX];
    char sha256[AR_SHA256_HEX];
    char place[256];
} ar_installed_entry;

typedef struct {
    ar_installed_entry *entries;
    size_t count;
    size_t capacity;
} ar_installed_table;

void ar_installed_free(ar_installed_table *table);
int ar_installed_load(const wchar_t *path, ar_installed_table *table);
int ar_installed_upsert(ar_installed_table *table, const char *id, const char *sha256, const char *place);
int ar_installed_save_atomic(const wchar_t *path, const ar_installed_table *table);
int ar_verify_installed(const wchar_t *dir, const wchar_t *installed_path, int *checked_out, int *problems_out);

/* setup_index.c */
int ar_index_parse(const char *text, size_t size, ar_index *index);
ar_layer *ar_index_layer(ar_index *index, const char *id);
int ar_index_select(ar_index *index, const char *requested_csv, int startup_only, int all);

/* setup_http.c */
typedef struct {
    int allow_http_localhost;       /* tests only: plain HTTP to 127.0.0.1/localhost */
    int max_attempts;
} ar_http_options;
int ar_http_get_small(const wchar_t *url, const ar_http_options *options, char **body, size_t *size, size_t limit);
int ar_http_download(const wchar_t *url, const wchar_t *destination, uint64_t expected_bytes,
                     const char *expected_sha256, const ar_http_options *options);

/* setup_checks.c */
#define AR_WSL2_MINIMUM_BUILD 19041   /* Windows 10 2004: WSL 2 and `wsl --install` */
typedef struct {
    DWORD major, minor, build;
    int wsl_executable;
    int wsl_service;
    int registered_distros;
    int virtualization_firmware;
    int hypervisor_present;
    int webview2_runtime;
    char webview2_version[64];
    ULONGLONG free_bytes;
} ar_checks;
int ar_free_space_bytes(const wchar_t *target_dir, ULONGLONG *free_bytes);
void ar_run_checks(const wchar_t *target_dir, ar_checks *checks);
int ar_print_checks(const ar_checks *checks);         /* returns 0 when ready */

#endif
