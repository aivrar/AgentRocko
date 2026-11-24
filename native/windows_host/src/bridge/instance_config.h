#ifndef AR_INSTANCE_CONFIG_H
#define AR_INSTANCE_CONFIG_H
#include <stddef.h>
#include <string.h>

typedef struct { char name[129]; char distro[80]; int port; } ar_instance_settings;

/* Values come only from the guardian's validated per-copy settings. */
static int ar_parse_instance(const char *name, const char *distro, const char *port,
                             ar_instance_settings *out) {
    if (!name && !distro) return 0;
    if (!name || !distro || !port || !*name || strlen(name) > 128) return -1;
    for (const unsigned char *p = (const unsigned char *)name; *p; ++p)
        if (*p < 32 || *p == 127) return -1;
    const char *prefix = "linbox-Agent_Rocko_";
    size_t head = strlen(prefix), length = strlen(distro);
    if (strncmp(distro, prefix, head) || length <= head || length > head + 48) return -1;
    for (size_t i = head; i < length; ++i) {
        unsigned char c = (unsigned char)distro[i];
        int alnum = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
        if (!alnum && (i == head || (c != '_' && c != '-'))) return -1;
    }
    unsigned value = 0;
    size_t digits = strlen(port);
    if (digits < 1 || digits > 5) return -1;
    for (size_t i = 0; i < digits; ++i) {
        if (port[i] < '0' || port[i] > '9') return -1;
        value = value * 10 + (unsigned)(port[i] - '0');
    }
    if (value < 1024 || value > 65535) return -1;
    strcpy(out->name, name); strcpy(out->distro, distro); out->port = (int)value;
    return 1;
}
#endif
