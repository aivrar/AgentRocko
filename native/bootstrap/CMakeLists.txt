cmake_minimum_required(VERSION 3.20)
project(agent_rocko_setup C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

if(NOT WIN32)
    message(FATAL_ERROR "The AR setup bootstrapper is Windows-only; the Linux launcher is separate.")
endif()

# A shared single file must start on a clean Windows install, so the C runtime
# is linked statically (no VCRUNTIME140.dll / Visual C++ Redistributable).
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

add_executable(agent_rocko_setup
    src/setup_main.c
    src/setup_checks.c
    src/setup_http.c
    src/setup_index.c
    src/setup_util.c
    agent-rocko-setup.manifest
)
target_compile_definitions(agent_rocko_setup PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
if(MSVC)
    # C5105: Windows SDK winbase.h under the conformant C11 preprocessor.
    target_compile_options(agent_rocko_setup PRIVATE /W4 /WX /utf-8 /sdl /wd5105)
endif()
target_link_libraries(agent_rocko_setup PRIVATE winhttp bcrypt shell32 advapi32)
set_target_properties(agent_rocko_setup PROPERTIES OUTPUT_NAME AgentRockoSetup)

include(CTest)
if(BUILD_TESTING)
    add_executable(setup_index_test tests/setup_index_test.c src/setup_index.c src/setup_util.c)
    target_compile_definitions(setup_index_test PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
    target_include_directories(setup_index_test PRIVATE src)
    if(MSVC)
        target_compile_options(setup_index_test PRIVATE /W4 /WX /utf-8 /wd5105)
    endif()
    target_link_libraries(setup_index_test PRIVATE bcrypt)
    add_test(NAME setup_index_test COMMAND setup_index_test)

    add_executable(setup_bootstrap_test tests/setup_bootstrap_test.c src/setup_checks.c src/setup_index.c src/setup_util.c)
    target_compile_definitions(setup_bootstrap_test PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN)
    target_include_directories(setup_bootstrap_test PRIVATE src)
    if(MSVC)
        target_compile_options(setup_bootstrap_test PRIVATE /W4 /WX /utf-8 /wd5105)
    endif()
    target_link_libraries(setup_bootstrap_test PRIVATE bcrypt advapi32 ws2_32)
    add_test(NAME setup_bootstrap_test COMMAND setup_bootstrap_test $<TARGET_FILE:agent_rocko_setup>)
endif()
