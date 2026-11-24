/* Bounded ABI/family probe only: no weights, GPU allocations or network. */
#include <stdio.h>
#include <string.h>
#include "audiocpp.h"

int main(int argc, char **argv) {
    if (argc != 2 || strcmp(argv[1], "--version") != 0) return 1;
    audiocpp_registry *registry = NULL;
    unsigned int expected = (AUDIOCPP_ABI_VERSION_MAJOR << 16) |
                            (AUDIOCPP_ABI_VERSION_MINOR << 8) | AUDIOCPP_ABI_VERSION_PATCH;
    if (audiocpp_abi_version() != expected) return 2;
    if (audiocpp_registry_create(NULL, &registry) != AUDIOCPP_OK) return 3;
    int found = 0;
    for (size_t i = 0; i < audiocpp_registry_family_count(registry); ++i) {
        const char *name = NULL;
        if (audiocpp_registry_family(registry, i, &name) != AUDIOCPP_OK) {
            audiocpp_registry_free(registry);
            return 4;
        }
        if (name && strcmp(name, "fish_drama3") == 0) found = 1;
    }
    audiocpp_registry_free(registry);
    if (!found) return 5;
    printf("audio.cpp %s ABI %u fish_drama3\n", audiocpp_build_version(), audiocpp_abi_version());
    return 0;
}
