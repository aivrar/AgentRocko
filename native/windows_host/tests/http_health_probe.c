#include <stdio.h>
#include <windows.h>
#include "bridge/http_bridge.h"

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    for (int index = 1; index < argc; ++index) {
        http_response_t response;
        ULONGLONG began = GetTickCount64();
        linux_error_t result = http_probe_status(argv[index], &response);
        printf("{\"result\":%d,\"status\":%d,\"body_bytes\":%llu,\"elapsed_ms\":%llu}\n",
            result, response.status_code, (unsigned long long)response.body_len,
            (unsigned long long)(GetTickCount64() - began));
        fflush(stdout);
        http_response_free(&response);
    }
    return 0;
}
