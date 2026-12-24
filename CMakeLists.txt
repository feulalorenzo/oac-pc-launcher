cmake_minimum_required(VERSION 3.20)
project(oac_pc CXX C)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Third-party code is not in the repository: run scripts/fetch-deps.sh first.
set(OAC_DEPS ${CMAKE_SOURCE_DIR}/deps CACHE PATH "downloaded dependencies (scripts/fetch-deps.sh)")
set(DYNARMIC_DIR ${CMAKE_SOURCE_DIR}/external/dynarmic CACHE PATH "")
set(MINIZ_DIR ${OAC_DEPS}/miniz CACHE PATH "")
set(SDL2_INCLUDE ${OAC_DEPS}/SDL2-2.32.10/include CACHE PATH "")
if(WIN32)
    set(DYNARMIC_BUILD ${CMAKE_SOURCE_DIR}/build/dynarmic-windows CACHE PATH "")
    set(SDL2_MINGW ${OAC_DEPS}/sdl2-mingw/SDL2-2.32.10/x86_64-w64-mingw32 CACHE PATH "")
    set(SDL2_LIB ${SDL2_MINGW}/lib/libSDL2.dll.a CACHE FILEPATH "")
else()
    set(DYNARMIC_BUILD ${CMAKE_SOURCE_DIR}/build/dynarmic-linux CACHE PATH "")
    find_library(SDL2_LIB NAMES SDL2-2.0 SDL2 libSDL2-2.0.so.0 PATHS /usr/lib/x86_64-linux-gnu /usr/lib64 /usr/lib)
    if(NOT SDL2_LIB)
        message(FATAL_ERROR "libSDL2 not found: install it (e.g. apt install libsdl2-2.0-0) or pass -DSDL2_LIB=/path/to/libSDL2-2.0.so.0")
    endif()
endif()

add_executable(oac
    src/main.cpp src/cpu.cpp src/elf_loader.cpp src/format.cpp src/hle_libc.cpp src/hle_abi.cpp src/hle_win.cpp src/hle_stdio.cpp
    src/hle_pthread.cpp src/hle_gles.cpp src/hle_android.cpp src/hle_sles.cpp src/jni.cpp src/java.cpp src/platform.cpp src/local_server.cpp
    ${MINIZ_DIR}/miniz.c)
target_include_directories(oac PRIVATE src ${MINIZ_DIR} ${DYNARMIC_DIR}/src ${SDL2_INCLUDE})
target_compile_options(oac PRIVATE "$<$<COMPILE_LANGUAGE:CXX>:SHELL:-include ${CMAKE_SOURCE_DIR}/src/prelude.h>" -Wno-deprecated-declarations)
target_link_libraries(oac PRIVATE
    ${DYNARMIC_BUILD}/src/dynarmic/libdynarmic.a
    ${DYNARMIC_BUILD}/externals/fmt/libfmt.a
    ${DYNARMIC_BUILD}/externals/mcl/src/libmcl.a
    ${DYNARMIC_BUILD}/externals/zydis/libZydis.a
    ${DYNARMIC_BUILD}/externals/zydis/zycore/libZycore.a
    ${SDL2_LIB})
option(OAC_STRIP "strip symbols from the executable" OFF)
if(OAC_STRIP)
    target_link_options(oac PRIVATE -s)
endif()
if(WIN32)
    target_compile_definitions(oac PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN _CRT_SECURE_NO_WARNINGS)
    target_link_libraries(oac PRIVATE ws2_32 bcrypt)
    # manifest: UTF-8 as the code page, for folders with accents in their name
    add_custom_command(OUTPUT oac.res COMMAND zrc /fo ${CMAKE_BINARY_DIR}/oac.res -- ${CMAKE_SOURCE_DIR}/src/oac.rc
        DEPENDS src/oac.rc src/oac.manifest WORKING_DIRECTORY ${CMAKE_SOURCE_DIR}/src)
    add_custom_target(oac_resources DEPENDS oac.res)
    add_dependencies(oac oac_resources)
    set_target_properties(oac PROPERTIES LINK_DEPENDS ${CMAKE_BINARY_DIR}/oac.res)
    target_link_libraries(oac PRIVATE ${CMAKE_BINARY_DIR}/oac.res)
    option(OAC_CONSOLE "Windows console subsystem (logs on screen)" OFF)
    if(NOT OAC_CONSOLE)
        target_link_options(oac PRIVATE -Wl,--subsystem,windows)
    endif()
    add_custom_command(TARGET oac POST_BUILD COMMAND ${CMAKE_COMMAND} -E copy_if_different ${SDL2_MINGW}/bin/SDL2.dll $<TARGET_FILE_DIR:oac>)
else()
    target_link_libraries(oac PRIVATE pthread dl)
endif()
