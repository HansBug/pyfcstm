cmake_minimum_required(VERSION 3.28...3.31)
project(CompiledSimulation LANGUAGES NONE)

set(FC_MODE auto CACHE STRING "auto, system or zig")
set(FC_ZIG "" CACHE FILEPATH "Zig installed alongside Python")
include(select.cmake)

# The packaged Zig binary has a known C driver invocation, including when
# there is no linker or developer kit on PATH. Custom requests always take
# the normal compiler identification and target path.
set(simple TRUE)
if(FC_COMPILE_OPTIONS OR FC_LINK_OPTIONS OR CMAKE_C_COMPILER_LAUNCHER OR CMAKE_C_LINKER_LAUNCHER OR
   NOT "$ENV{CMAKE_C_COMPILER_LAUNCHER}" STREQUAL "" OR NOT "$ENV{CMAKE_C_LINKER_LAUNCHER}" STREQUAL "" OR
   CMAKE_TOOLCHAIN_FILE OR NOT "$ENV{CFLAGS}" STREQUAL "" OR
   NOT "$ENV{LDFLAGS}" STREQUAL "" OR NOT "$ENV{SDKROOT}" STREQUAL "")
    set(simple FALSE)
endif()

set(flags -O3 -DNDEBUG -g0 -std=c99 -ffp-contract=off -fno-strict-aliasing -fvisibility=hidden)
set(quick FALSE)
if(FC_SELECTED MATCHES "^(explicit-zig|pip-zig-fallback)$" AND simple)
    set(quick TRUE)
    set(driver "${FC_ZIG}")
    set(required cc)
    set(kind Zig)
    execute_process(COMMAND "${FC_ZIG}" version OUTPUT_VARIABLE version
        OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
else()
    enable_language(C)
    if(NOT CMAKE_SIZEOF_VOID_P)
        # Toolchain files can skip ABI detection. CMake can also accept
        # a working MSVC compiler after its ABI executable failed to link.
        # Check the target width without running or linking an executable.
        include(CheckCSourceCompiles)
        set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)
        check_c_source_compiles(
            "typedef char check_width[sizeof(void *) == ${FC_POINTER_SIZE} ? 1 : -1];"
            FC_POINTER_SIZE_MATCHES)
    else()
        set(FC_POINTER_SIZE_MATCHES FALSE)
        if(CMAKE_SIZEOF_VOID_P EQUAL FC_POINTER_SIZE)
            set(FC_POINTER_SIZE_MATCHES TRUE)
        endif()
    endif()
    if(NOT FC_POINTER_SIZE_MATCHES)
        message(FATAL_ERROR "C compiler and Python have different pointer sizes")
    endif()
    set(driver "${CMAKE_C_COMPILER}")
    string(STRIP "${CMAKE_C_COMPILER_ARG1}" required)
    set(kind "${CMAKE_C_COMPILER_ID}")
    set(version "${CMAKE_C_COMPILER_VERSION}")
    if(simple AND CMAKE_SYSTEM_NAME STREQUAL "Linux" AND
       kind MATCHES "^(GNU|Clang)$" AND NOT required AND NOT CMAKE_SYSROOT)
        set(quick TRUE)
    endif()
endif()

file(WRITE "${CMAKE_BINARY_DIR}/identity.txt"
    "${FC_SELECTED}\n${driver}\n${required}\n${kind}\n${version}\n${FC_HOST}\n")
if(quick)
    file(WRITE "${CMAKE_BINARY_DIR}/launchers.txt" "")
    if(CMAKE_HOST_WIN32)
        set(out model.dll)
        set(shared -shared)
    elseif(CMAKE_HOST_APPLE)
        set(out model.dylib)
        set(shared -dynamiclib -fPIC)
        set(libs -lm)
    else()
        set(out model.so)
        set(shared -shared -fPIC)
        set(libs -lm)
    endif()
    add_custom_command(OUTPUT "${out}"
        COMMAND "${driver}" ${required} ${flags} ${shared} "${FC_SOURCE}/model.c" -o "${out}" ${libs}
        DEPENDS "${driver}" "${FC_SOURCE}/model.c" "${FC_SOURCE}/model_api.h"
                "${FC_SOURCE}/stamp.h" "${FC_SOURCE}/machine.c" "${FC_SOURCE}/machine.h"
        VERBATIM)
    add_custom_target(model DEPENDS "${out}")
    file(WRITE "${CMAKE_BINARY_DIR}/model-path.txt" "${CMAKE_BINARY_DIR}/${out}")
else()
    add_library(model SHARED "${FC_SOURCE}/model.c")
    if(MSVC OR CMAKE_C_COMPILER_FRONTEND_VARIANT STREQUAL "MSVC")
        set_property(TARGET model PROPERTY C_STANDARD 11)
        target_compile_options(model PRIVATE /O2 /fp:precise /utf-8)
    else()
        set_property(TARGET model PROPERTY C_STANDARD 99)
        target_compile_options(model PRIVATE ${flags})
    endif()
    if(NOT WIN32)
        target_link_libraries(model PRIVATE m)
    endif()
    set_target_properties(model PROPERTIES C_STANDARD_REQUIRED YES C_EXTENSIONS NO PREFIX "" NO_SONAME YES)
    # Include launchers supplied by toolchain files and the environment.
    file(GENERATE OUTPUT "${CMAKE_BINARY_DIR}/launchers.txt"
        CONTENT "$<TARGET_GENEX_EVAL:model,$<TARGET_PROPERTY:model,C_COMPILER_LAUNCHER>>\n$<TARGET_GENEX_EVAL:model,$<TARGET_PROPERTY:model,C_LINKER_LAUNCHER>>\n")
    target_compile_options(model PRIVATE ${FC_COMPILE_OPTIONS})
    target_link_options(model PRIVATE ${FC_LINK_OPTIONS})
    file(GENERATE OUTPUT "${CMAKE_BINARY_DIR}/model-path.txt" CONTENT "$<TARGET_FILE:model>")
endif()
