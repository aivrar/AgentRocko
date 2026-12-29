/* Parse the tab-separated release.index written by packaging/distribution/release_manifest.py. */
#include "setup.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_FIELDS 10

static int copy_field(char *out, size_t capacity, const char *value) {
    size_t length = strlen(value);
    if (length == 0 || length >= capacity) return 0;
    memcpy(out, value, length + 1);
    return 1;
}

static int parse_size(const char *text, uint64_t *out) {
    if (!*text || strlen(text) > 19) return 0;
    uint64_t value = 0;
    for (const char *p = text; *p; p++) {
        if (*p < '0' || *p > '9') return 0;
        value = value * 10 + (uint64_t)(*p - '0');
    }
    *out = value;
    return 1;
}

static int is_identifier(const char *text) {
    size_t length = strlen(text);
    if (length == 0 || length >= AR_NAME_MAX || text[0] < 'a' || text[0] > 'z') return 0;
    for (size_t i = 0; i < length; i++) {
        char c = text[i];
        if (!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-')) return 0;
    }
    return 1;
}

static int one_of(const char *value, const char *const *choices) {
    for (; *choices; choices++) {
        if (strcmp(value, *choices) == 0) return 1;
    }
    return 0;
}

ar_layer *ar_index_layer(ar_index *index, const char *id) {
    for (int i = 0; i < index->layer_count; i++) {
        if (strcmp(index->layers[i].id, id) == 0) return &index->layers[i];
    }
    return NULL;
}

int ar_index_parse(const char *text, size_t size, ar_index *index) {
    static const char *const kinds[] = {"app", "rootfs-base", "rootfs-layer", "native-tool", "offline-bundle", NULL};
    static const char *const installs[] = {"startup", "background", "on-demand", "never", NULL};
    memset(index, 0, sizeof(*index));
    if (size == 0 || size > (1 << 20) || memchr(text, '\0', size)) return ar_fail("release index is empty or too large");
    char *copy = (char *)malloc(size + 1);
    if (!copy) return ar_fail("out of memory");
    memcpy(copy, text, size);
    copy[size] = '\0';
    int line_number = 0, format_seen = 0, result = 0;
    char *context = NULL;
    for (char *line = strtok_s(copy, "\n", &context); line; line = strtok_s(NULL, "\n", &context)) {
        line_number++;
        char *fields[MAX_FIELDS];
        int count = 0;
        char *field_context = NULL;
        for (char *field = strtok_s(line, "\t", &field_context); field && count < MAX_FIELDS;
             field = strtok_s(NULL, "\t", &field_context)) {
            fields[count++] = field;
        }
        if (count == 0) continue;
        if (line_number == 1) {
            if (count != 2 || strcmp(fields[0], "format") != 0 || strcmp(fields[1], "1") != 0) {
                result = ar_fail("unsupported release index format");
                break;
            }
            format_seen = 1;
        } else if (strcmp(fields[0], "release") == 0 && count == 2) {
            if (!ar_is_safe_name(fields[1]) || !copy_field(index->release_id, sizeof(index->release_id), fields[1])) {
                result = ar_fail("invalid release id on line %d", line_number);
                break;
            }
        } else if (strcmp(fields[0], "layer") == 0 && count == 8) {
            if (index->layer_count >= AR_MAX_LAYERS) { result = ar_fail("too many layers"); break; }
            ar_layer *layer = &index->layers[index->layer_count];
            if (!is_identifier(fields[1]) || ar_index_layer(index, fields[1])
                || !one_of(fields[2], kinds) || !one_of(fields[3], installs)
                || !ar_is_safe_name(fields[4]) || !parse_size(fields[5], &layer->bytes)
                || !ar_is_sha256_hex(fields[6]) || strlen(fields[7]) >= sizeof(layer->requires)) {
                result = ar_fail("invalid layer on line %d", line_number);
                break;
            }
            copy_field(layer->id, sizeof(layer->id), fields[1]);
            copy_field(layer->kind, sizeof(layer->kind), fields[2]);
            copy_field(layer->install, sizeof(layer->install), fields[3]);
            copy_field(layer->file_name, sizeof(layer->file_name), fields[4]);
            copy_field(layer->sha256, sizeof(layer->sha256), fields[6]);
            copy_field(layer->requires, sizeof(layer->requires), fields[7]);
            index->layer_count++;
        } else if (strcmp(fields[0], "part") == 0 && count == 5) {
            if (index->part_count >= AR_MAX_PARTS) { result = ar_fail("too many parts"); break; }
            ar_part *part = &index->parts[index->part_count];
            if (!ar_index_layer(index, fields[1]) || !ar_is_safe_name(fields[2])
                || !parse_size(fields[3], &part->bytes) || !ar_is_sha256_hex(fields[4])) {
                result = ar_fail("invalid part on line %d", line_number);
                break;
            }
            copy_field(part->layer, sizeof(part->layer), fields[1]);
            copy_field(part->file, sizeof(part->file), fields[2]);
            copy_field(part->sha256, sizeof(part->sha256), fields[4]);
            index->part_count++;
        } else {
            result = ar_fail("unrecognized release index line %d", line_number);
            break;
        }
    }
    free(copy);
    if (result) return result;
    if (!format_seen || !index->release_id[0] || index->layer_count == 0) return ar_fail("release index is incomplete");
    /* Parts must add up to each layer; requirements must name earlier layers. */
    for (int i = 0; i < index->layer_count; i++) {
        ar_layer *layer = &index->layers[i];
        uint64_t total = 0;
        int parts = 0;
        for (int p = 0; p < index->part_count; p++) {
            if (strcmp(index->parts[p].layer, layer->id) == 0) {
                if (index->parts[p].bytes > UINT64_MAX - total)
                    return ar_fail("layer %s part sizes overflow", layer->id);
                total += index->parts[p].bytes;
                parts++;
            }
        }
        if (parts == 0 || total != layer->bytes) return ar_fail("layer %s parts do not add up", layer->id);
        if (strcmp(layer->requires, "-") != 0) {
            char requires[256];
            strcpy_s(requires, sizeof(requires), layer->requires);
            char *req_context = NULL;
            for (char *id = strtok_s(requires, "+", &req_context); id; id = strtok_s(NULL, "+", &req_context)) {
                ar_layer *dependency = ar_index_layer(index, id);
                if (!dependency || dependency >= layer) return ar_fail("layer %s has an invalid requirement", layer->id);
            }
        }
    }
    return 0;
}

static void select_with_requirements(ar_index *index, ar_layer *layer) {
    if (layer->selected) return;
    layer->selected = 1;
    if (strcmp(layer->requires, "-") == 0) return;
    char requires[256];
    strcpy_s(requires, sizeof(requires), layer->requires);
    char *context = NULL;
    for (char *id = strtok_s(requires, "+", &context); id; id = strtok_s(NULL, "+", &context)) {
        ar_layer *dependency = ar_index_layer(index, id);
        if (dependency) select_with_requirements(index, dependency);
    }
}

int ar_index_select(ar_index *index, const char *requested_csv, int startup_only, int all) {
    for (int i = 0; i < index->layer_count; i++) index->layers[i].selected = 0;
    if (requested_csv && *requested_csv) {
        char requested[512];
        if (strcpy_s(requested, sizeof(requested), requested_csv) != 0) return ar_fail("layer list is too long");
        char *context = NULL;
        for (char *id = strtok_s(requested, ",", &context); id; id = strtok_s(NULL, ",", &context)) {
            ar_layer *layer = ar_index_layer(index, id);
            if (!layer) return ar_fail("unknown layer: %s", id);
            select_with_requirements(index, layer);
        }
        return 0;
    }
    for (int i = 0; i < index->layer_count; i++) {
        ar_layer *layer = &index->layers[i];
        if (strcmp(layer->install, "never") == 0) continue;
        if (all || (startup_only && strcmp(layer->install, "startup") == 0)) select_with_requirements(index, layer);
    }
    return 0;
}
