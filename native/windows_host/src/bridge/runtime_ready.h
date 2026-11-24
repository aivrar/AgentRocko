#ifndef AR_RUNTIME_READY_H
#define AR_RUNTIME_READY_H
#include <stdio.h>
#include <string.h>

/* The guardian writes this per-launch acknowledgement only after matching the
 * server's existing build_id and exact instance_id. No new guest API needed. */
static int ar_runtime_ready_file(FILE *file, const char *instance) {
    if (!file || !instance || !instance[0] || strlen(instance) > 128) return 0;
    char bytes[132];
    size_t count = fread(bytes, 1, sizeof(bytes), file);
    size_t length = strlen(instance);
    return count == length + 1 && memcmp(bytes, instance, length) == 0 && bytes[length] == '\n';
}
#endif
