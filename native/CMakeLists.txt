cmake_minimum_required(VERSION 3.18...3.31)
project(cws_native LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "" FORCE)
endif()

# build.ps1 and scikit-build-core pass Python_EXECUTABLE; a bare configure (e.g. the VS Code
# CMake extension) would otherwise pick a system Python without nanobind, so default to the
# repo's .venv when present.
if(NOT DEFINED Python_EXECUTABLE)
  foreach(_cws_py "${CMAKE_CURRENT_SOURCE_DIR}/../.venv/Scripts/python.exe"
                  "${CMAKE_CURRENT_SOURCE_DIR}/../.venv/bin/python")
    if(EXISTS "${_cws_py}")
      get_filename_component(_cws_py "${_cws_py}" ABSOLUTE)
      set(Python_EXECUTABLE "${_cws_py}" CACHE FILEPATH "Python interpreter (with nanobind)")
      break()
    endif()
  endforeach()
endif()
find_package(Python 3.11 COMPONENTS Interpreter Development.Module REQUIRED)
execute_process(
  COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE nanobind_ROOT
  RESULT_VARIABLE _cws_nb_rc ERROR_QUIET)
if(NOT _cws_nb_rc EQUAL 0)
  message(FATAL_ERROR "nanobind is not installed for ${Python_EXECUTABLE}. "
          "Install it (pip install nanobind) or configure with -DPython_EXECUTABLE=<venv python>.")
endif()
find_package(nanobind CONFIG REQUIRED)

# Source digest (cws_native.SOURCE_HASH), regenerated whenever a source file changes;
# engine/native.py compares it with the checkout to detect a stale module.
file(GLOB CWS_HASHED_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp"
     "${CMAKE_CURRENT_SOURCE_DIR}/src/*.h")
set(CWS_GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/gen")
add_custom_command(
  OUTPUT "${CWS_GEN_DIR}/src_hash.h"
  COMMAND "${CMAKE_COMMAND}" "-DSRC_DIR=${CMAKE_CURRENT_SOURCE_DIR}/src" "-DOUT=${CWS_GEN_DIR}/src_hash.h"
          -P "${CMAKE_CURRENT_SOURCE_DIR}/cmake/src_hash.cmake"
  DEPENDS ${CWS_HASHED_SOURCES} "${CMAKE_CURRENT_SOURCE_DIR}/cmake/src_hash.cmake"
  COMMENT "cws_native source hash"
  VERBATIM)

nanobind_add_module(cws_native NB_STATIC NOMINSIZE
  src/module.cpp
  src/frame.cpp
  src/registry.cpp
  src/hooks_b1.cpp
  src/hooks_b2.cpp
  src/hooks_b3.cpp
  src/hooks_b4.cpp
  src/hooks_b5.cpp
  src/hooks_b6.cpp
  src/search.cpp
  "${CWS_GEN_DIR}/src_hash.h"
)
target_include_directories(cws_native PRIVATE "${CWS_GEN_DIR}")

# Bit-exact float32 / double semantics: no fast-math, no FMA contraction, SSE2 only.
if(MSVC)
  string(REGEX REPLACE "/O[0-9bdgistxy]+" "" CMAKE_CXX_FLAGS_RELEASE "${CMAKE_CXX_FLAGS_RELEASE}")
  target_compile_options(cws_native PRIVATE /O2 /fp:precise /std:c++20 /EHsc /W3 /permissive-)
else()
  target_compile_options(cws_native PRIVATE -O2 -ffp-contract=off -fno-fast-math -std=c++20 -Wall)
  if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|AMD64|i.86")
    target_compile_options(cws_native PRIVATE -msse2 -mfpmath=sse)
  endif()
endif()

install(TARGETS cws_native LIBRARY DESTINATION .)
