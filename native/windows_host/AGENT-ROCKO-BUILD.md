Agent Rocko owns this runtime host source. Its original snapshot and hashes are
recorded in UPSTREAM-SOURCE.json. The external template is not modified or used
as a binary input by the portable builder.

Build with `packaging/windows/build_native_host.ps1` on Windows using Visual
Studio 2022's C/C++ tools and CMake. The build uses two compilation jobs by
default, runs CTest, and writes `build/windows-host/native-host-build.json` with
source and output identities. The output is
`build/windows-host/Release/AgentRockoRuntime.exe`.

For an offline build, supply both `-WebViewSource` (a clean checkout at the
pinned commit in CMakeLists.txt) and `-WebView2Root` (the unpacked SDK).
Otherwise CMake obtains its pinned WebView dependency. Existing CMake cache
settings are retained for incremental builds.

Windows builds statically link the SDK's WebView2LoaderStatic.lib for the target
architecture. The wrapper's private fallback loader is disabled: portable cache
selection and the optional test connection must use the official SDK handling.
No separate loader DLL or machine registry setting is required.

Building does not install or start the host. Runtime replacement must use a
coherent portable envelope and its existing guardian qualification/recovery
path. A successful unit test is not native startup acceptance.
