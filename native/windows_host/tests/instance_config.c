#include "bridge/instance_config.h"
#include "bridge/runtime_ready.h"
#undef NDEBUG
#include <assert.h>
int main(void) {
    FILE *ready = tmpfile();
    assert(ready);
    fputs("launch-current\n", ready); rewind(ready);
    assert(ar_runtime_ready_file(ready,"launch-current")); rewind(ready);
    assert(!ar_runtime_ready_file(ready,"launch-another")); fclose(ready);
    assert(!ar_runtime_ready_file(NULL,"launch-current"));
    ar_instance_settings value;
    assert(ar_parse_instance(NULL, NULL, NULL, &value) == 0);
    assert(ar_parse_instance("Agent Rocko - Tester", "linbox-Agent_Rocko_Tester", "10191", &value) == 1);
    assert(value.port == 10191 && !strcmp(value.distro, "linbox-Agent_Rocko_Tester"));
    assert(ar_parse_instance("Tester", "Ubuntu", "10191", &value) == -1);
    assert(ar_parse_instance("Tester", "linbox-Agent_Rocko_Tester", "10191;exit", &value) == -1);
    assert(ar_parse_instance("Tester", "linbox-Agent_Rocko_Tester", "70000", &value) == -1);
    assert(ar_parse_instance("Tester", "linbox-Agent_Rocko_Tester", "80", &value) == -1);
    assert(ar_parse_instance("Bad\nName", "linbox-Agent_Rocko_Tester", "10191", &value) == -1);
    return 0;
}
