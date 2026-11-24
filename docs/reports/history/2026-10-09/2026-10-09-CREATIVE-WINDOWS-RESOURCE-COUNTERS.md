# C869: reliable bounded Windows host pressure readings

The C868 UI twice refused a worker start before effects because headroom was unknown. Captured earlier CIM output identified intermittent Win32_PerfFormattedData query timeouts. The fixed PowerShell observer now uses documented kernel32 GlobalMemoryStatusEx and GetSystemTimes through an in-process interop type, requiring no installed Windows Python or added dependency. It samples CPU for 100 ms, validates monotonic counters and reads current physical RAM. All process time/output bounds, CPU/memory margins and three-second freshness requirements remain. No healthy fallback or admission bypass is introduced.

GetSystemTimes only covers one processor group above 64 logical processors. The observer explicitly detects that case and retains the existing whole-system CIM CPU query; it never mislabels one group as the entire host. This large-host path is source-checked, not live qualified here. Native query or type-compilation failures remain unknown and fail closed. PowerShell compiles only the small interop type for that query, not an AR application/guardian build or installed delivery.

Three prototype observations succeeded in 2.01â€“2.26 seconds. The actual final-source WSL guard, including its simultaneous GPU query, completed in 2.665 seconds and refused because Windows CPU was genuinely 86.9%, despite low guest CPU and ample RAM. This is useful pressure feedback, not a performance pass under load or evidence identifying which program caused it.

46 existing admission/Omni-wait cases passed on final production source. The new native-observer test initially used a PowerShell alias unavailable in version 5.1; after changing only that test to UInt64, its rerun passed. It exercises the actual production query, native structure size and idle/full/half CPU, zero interval, impossible idle and reversed-counter refusals. Ruff and unchanged-line checks pass. No extra full-suite run.

References: https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getsystemtimes and https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/nf-sysinfoapi-globalmemorystatusex . The earlier source app is being stopped cleanly; current-source UI qualification follows after ordinary restart. No model was loaded by the failed starts.

