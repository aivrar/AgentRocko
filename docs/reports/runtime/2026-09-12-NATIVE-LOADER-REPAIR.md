# Native loader and test connection — 2026-09-12

Installed source198/native197/guardian171. The standard SDK static loader restores
portable browser storage. The QA launcher also passes the documented
`--edge-webview-switches=--remote-debugging-port=9229` host argument. A live child
process check confirms both `E:\AgentRocko\cache\EBWebView` and the debug port on
WebView2 runtime152.0.4191.66. Native196 full acceptance passed in225.029s;
native198 passed in175.266s, Ready151.435s, no page errors/all four resource counts0.

Native141 used the wrapper's built-in fallback loader. Its host process had the
correct two environment settings, but the browser used the Windows roaming profile
and omitted debugging. Source inspection showed the fallback calls a private runtime
export instead of the SDK entry point. Native197 disables that path and statically
links the existing SDK1.0.1150.38 loader. Three native checks passed in4.77s; the exact
six-file envelope was installed through the existing guardian replacement authority.
No registry override, separate loader DLL, runtime downgrade or user-profile migration.

The first native197 launch fixed storage but still ignored the environment debug
argument. A small standalone window reproduced that behavior independently of AR.
The current stable SDK1.0.4191.47 was downloaded to the E: build tree and tested in
the probe only; it did not restore environment-based debugging. The explicit host
argument worked with both SDK versions. The existing SDK plus explicit argument
also retained the portable path, so no newer SDK was installed into AR. Every probe
terminated with zero surviving processes. The newer-SDK probe used its Windows
default profile; it is not evidence of portable newer-SDK behavior.

Microsoft documents the SDK entry point and host argument here:
https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/webview2-idl?view=webview2-1.0.2478.35
https://learn.microsoft.com/en-us/microsoft-edge/webview2/reference/win32/icorewebview2environmentoptions
An upstream report describes a similar environment/debugging regression, but does
not establish the exact internal cause of our runtime152 result:
https://github.com/MicrosoftEdge/WebView2Feedback/issues/5645

Evidence is in artifacts/qa/harness-readiness-20260907: native196-environment.json,
native196-first-launch-failure.json, native197-first-launch-failure.json,
native197-build-receipt.json, native197-ctest.txt, native197-installed.json,
native197-loader-probe.json, native198-loader-probe-*.json,
native197-browser-settings.json and launch197-resumed.json.

The normal server shutdown API confirmed idle resource counts and clean shutdown
before the two controlled restarts. With CDP absent and the computer-use native
pipe unavailable, the tester then closed only the exact launcher/native host.
These were API-assisted shutdowns, not successful native Shutdown-button tests.
Tester fixes retained: correct success-envelope depth, allow the Windows forwarding
listener to settle, and account for WebView2's EBWebView storage subdirectory.
No repeated model dispatch or repeated shutdown API request was used for recovery.
The later source196-to198 restart successfully exercised the actual native Shutdown
button and confirmed the launcher, host and distro stopped before installation.
