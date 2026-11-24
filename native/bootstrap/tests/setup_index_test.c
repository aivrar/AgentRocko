/* Unit checks for the release.index parser and layer selection. */
#include "setup.h"

#include <stdio.h>
#include <string.h>

static int failures = 0;
#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #condition); failures++; } } while (0)

static const char *H64 = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

static int parse(const char *text, ar_index *index) {
    return ar_index_parse(text, strlen(text), index);
}

int main(void) {
    static ar_index index;
    char valid[2048];
    snprintf(valid, sizeof(valid),
             "format\t1\nrelease\tar-2026.09.27\n"
             "layer\tapp\tapp\tstartup\tapp.tar.gz\t10\t%s\t-\n"
             "part\tapp\tapp.part000\t10\t%s\n"
             "layer\tbase\trootfs-base\tstartup\trootfs.tar.gz\t30\t%s\tapp\n"
             "part\tbase\tbase.part000\t20\t%s\n"
             "part\tbase\tbase.part001\t10\t%s\n"
             "layer\tvllm\trootfs-layer\ton-demand\tvllm.tar.xz\t5\t%s\tbase\n"
             "part\tvllm\tvllm.part000\t5\t%s\n",
             H64, H64, H64, H64, H64, H64, H64);
    CHECK(parse(valid, &index) == 0);
    CHECK(index.layer_count == 3 && index.part_count == 4);
    CHECK(strcmp(index.release_id, "ar-2026.09.27") == 0);

    CHECK(ar_index_select(&index, NULL, 1, 0) == 0);
    CHECK(index.layers[0].selected && index.layers[1].selected && !index.layers[2].selected);
    CHECK(ar_index_select(&index, "vllm", 0, 0) == 0);           /* pulls in base and app */
    CHECK(index.layers[0].selected && index.layers[1].selected && index.layers[2].selected);
    CHECK(ar_index_select(&index, "missing", 0, 0) != 0);

    char bad[2048];
    /* Traversal in a part file name. */
    snprintf(bad, sizeof(bad), "format\t1\nrelease\tr1\nlayer\tapp\tapp\tstartup\tapp.tar\t1\t%s\t-\n"
             "part\tapp\t..\\evil.part000\t1\t%s\n", H64, H64);
    CHECK(parse(bad, &index) != 0);
    /* Parts that do not add up to the layer size. */
    snprintf(bad, sizeof(bad), "format\t1\nrelease\tr1\nlayer\tapp\tapp\tstartup\tapp.tar\t2\t%s\t-\n"
             "part\tapp\tapp.part000\t1\t%s\n", H64, H64);
    CHECK(parse(bad, &index) != 0);
    /* A requirement on a later (or unknown) layer. */
    snprintf(bad, sizeof(bad), "format\t1\nrelease\tr1\nlayer\tapp\tapp\tstartup\tapp.tar\t1\t%s\tbase\n"
             "part\tapp\tapp.part000\t1\t%s\n", H64, H64);
    CHECK(parse(bad, &index) != 0);
    /* Unsupported format and bad hashes. */
    CHECK(parse("format\t2\nrelease\tr1\n", &index) != 0);
    snprintf(bad, sizeof(bad), "format\t1\nrelease\tr1\nlayer\tapp\tapp\tstartup\tapp.tar\t1\t%s\t-\n"
             "part\tapp\tapp.part000\t1\tABC\n", H64);
    CHECK(parse(bad, &index) != 0);

    CHECK(ar_is_safe_name("rootfs.tar.gz") && !ar_is_safe_name(".hidden") && !ar_is_safe_name("a/b")
          && !ar_is_safe_name("a..b") && !ar_is_safe_name("C:x"));
    char digest[AR_SHA256_HEX];
    CHECK(ar_sha256_buffer("abc", 3, digest)
          && strcmp(digest, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0);

    if (failures == 0) printf("setup_index_test: all checks passed\n");
    return failures ? 1 : 0;
}
