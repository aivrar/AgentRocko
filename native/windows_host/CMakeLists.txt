cmake_minimum_required(VERSION 3.20)
project(linux_template C CXX)

include(CTest)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

include(FetchContent)

# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------
option(ENABLE_WHPX "Build WHPX backend (requires Windows SDK)" ON)

# --------------------------------------------------------------------------
# Core library sources
# --------------------------------------------------------------------------
set(CORE_SOURCES
    src/linux/detect.c
    src/linux/stub_backend.c
    src/bridge/pipe_bridge.c
    src/bridge/http_bridge.c
    src/bridge/fs_bridge.c
    src/bridge/service.c
    src/bridge/provision.c
    src/gui/webview_gui.c
)

if(WIN32)
    list(APPEND CORE_SOURCES
        src/gui/storage.cpp
        src/linux/wsl_backend.c
        src/linux/qemu_backend.c
        src/linux/tinyemu_backend.c
    )
    if(ENABLE_WHPX)
        include(CheckIncludeFiles)
        check_include_files("windows.h;WinHvPlatform.h" HAVE_WHPX_HEADER)
        if(HAVE_WHPX_HEADER)
            list(APPEND CORE_SOURCES src/linux/whpx_backend.c)
        else()
            message(STATUS "WHPX: header not found, disabling")
        endif()
    endif()
elseif(APPLE)
    list(APPEND CORE_SOURCES src/linux/qemu_backend_posix.c)
elseif(UNIX)
    list(APPEND CORE_SOURCES
        src/linux/native_backend.c
        src/linux/qemu_backend_posix.c
    )
endif()

# --------------------------------------------------------------------------
# WebView (auto-fetched)
# --------------------------------------------------------------------------
FetchContent_Declare(
    webview
    GIT_REPOSITORY https://github.com/webview/webview
    # Upstream 0.12.0, pinned to the inspected source commit.
    GIT_TAG        3ab4b5d722438fc8a13e6ca830c5e2372d19a01d
)
FetchContent_MakeAvailable(webview)

if(WIN32)
    # The fallback loader calls private runtime exports and bypasses the SDK's
    # environment overrides, including our portable cache and optional QA port.
    # Link Microsoft's SDK loader statically so neither PATH nor an adjacent DLL
    # can silently select a different loader implementation.
    if(CMAKE_GENERATOR_PLATFORM STREQUAL "ARM64")
        set(AR_WEBVIEW2_ARCH arm64)
    elseif(CMAKE_SIZEOF_VOID_P EQUAL 8)
        set(AR_WEBVIEW2_ARCH x64)
    else()
        set(AR_WEBVIEW2_ARCH x86)
    endif()
    find_library(AR_WEBVIEW2_LOADER_STATIC WebView2LoaderStatic
        PATHS "${MSWebView2_INCLUDE_DIR}/../${AR_WEBVIEW2_ARCH}"
        NO_DEFAULT_PATH REQUIRED)
    target_compile_definitions(webview_core_headers INTERFACE
        WEBVIEW_MSWEBVIEW2_BUILTIN_IMPL=0 WEBVIEW_MSWEBVIEW2_EXPLICIT_LINK=0)
    target_link_libraries(webview_core_headers INTERFACE "${AR_WEBVIEW2_LOADER_STATIC}")
endif()

# --------------------------------------------------------------------------
# Core library
# --------------------------------------------------------------------------
add_library(linux_core STATIC ${CORE_SOURCES})
target_include_directories(linux_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_link_libraries(linux_core PUBLIC webview::core_static)
target_compile_definitions(linux_core PUBLIC HAVE_WEBVIEW)

if(WIN32 AND ENABLE_WHPX AND HAVE_WHPX_HEADER)
    target_compile_definitions(linux_core PUBLIC HAVE_WHPX)
endif()

if(WIN32)
    target_compile_definitions(linux_core PUBLIC
        UNICODE _UNICODE _CRT_SECURE_NO_WARNINGS)
    target_link_libraries(linux_core PUBLIC winhttp ws2_32 dwmapi)
    target_include_directories(linux_core PRIVATE "${MSWebView2_INCLUDE_DIR}")
elseif(APPLE)
    target_compile_options(linux_core PUBLIC -Wall -Wextra)
    find_library(COCOA_FRAMEWORK Cocoa)
    find_library(WEBKIT_FRAMEWORK WebKit)
    target_link_libraries(linux_core PUBLIC pthread ${COCOA_FRAMEWORK} ${WEBKIT_FRAMEWORK})
elseif(UNIX)
    target_compile_options(linux_core PUBLIC -Wall -Wextra -Wpedantic)
    target_link_libraries(linux_core PUBLIC pthread)
endif()

# --------------------------------------------------------------------------
# The one executable
# --------------------------------------------------------------------------
if(WIN32)
    add_executable(linux_template WIN32 src/main.c resources/agent-rocko.rc)
    target_include_directories(linux_template PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/resources")
else()
    add_executable(linux_template src/main.c)
endif()
target_link_libraries(linux_template PRIVATE linux_core)
set_target_properties(linux_template PROPERTIES OUTPUT_NAME AgentRockoRuntime)

if(BUILD_TESTING)
    add_executable(runtime_instance_config_test tests/instance_config.c)
    target_include_directories(runtime_instance_config_test PRIVATE src)
    add_test(NAME runtime_instance_config COMMAND runtime_instance_config_test)
    add_executable(runtime_qemu_capture_test tests/qemu_ssh_capture.c)
    target_include_directories(runtime_qemu_capture_test PRIVATE src)
    if(NOT WIN32)
        target_compile_definitions(runtime_qemu_capture_test PRIVATE _POSIX_C_SOURCE=200809L)
    endif()
    add_test(NAME runtime_qemu_capture COMMAND runtime_qemu_capture_test)
    set_tests_properties(runtime_qemu_capture PROPERTIES TIMEOUT 25)
    add_executable(runtime_readiness_test
        tests/service_readiness.c src/bridge/service.c)
    target_include_directories(runtime_readiness_test PRIVATE src)
    if(WIN32)
        target_compile_definitions(runtime_readiness_test PRIVATE _CRT_SECURE_NO_WARNINGS)
    else()
        target_compile_definitions(runtime_readiness_test PRIVATE _POSIX_C_SOURCE=200809L)
        target_link_libraries(runtime_readiness_test PRIVATE pthread)
    endif()
    add_test(NAME runtime_readiness COMMAND runtime_readiness_test)
    add_test(NAME runtime_status_json COMMAND runtime_readiness_test status)
    if(WIN32)
        find_package(Python3 REQUIRED COMPONENTS Interpreter)
        add_executable(runtime_http_probe_test
            tests/http_health_probe.c src/bridge/http_bridge.c)
        target_include_directories(runtime_http_probe_test PRIVATE src)
        target_compile_definitions(runtime_http_probe_test PRIVATE _CRT_SECURE_NO_WARNINGS)
        target_link_libraries(runtime_http_probe_test PRIVATE winhttp)
        add_test(NAME runtime_http_health
            COMMAND Python3::Interpreter ${CMAKE_CURRENT_SOURCE_DIR}/tests/http_health_probe.py
                    $<TARGET_FILE:runtime_http_probe_test>)
        set_tests_properties(runtime_http_health PROPERTIES TIMEOUT 30)
    endif()
endif()

# --------------------------------------------------------------------------
# Install
# --------------------------------------------------------------------------
install(TARGETS linux_template RUNTIME DESTINATION bin)

# --------------------------------------------------------------------------
# Info
# --------------------------------------------------------------------------
message(STATUS "")
message(STATUS "=== linux-template ===")
message(STATUS "Platform: ${CMAKE_SYSTEM_NAME}")
message(STATUS "Compiler: ${CMAKE_C_COMPILER_ID}")
if(WIN32)
    message(STATUS "WHPX:     ${ENABLE_WHPX} (header: ${HAVE_WHPX_HEADER})")
elseif(APPLE)
    message(STATUS "Backend:  QEMU (via Homebrew)")
    message(STATUS "GUI:      WebKit (Cocoa)")
endif()
message(STATUS "======================")
message(STATUS "")
