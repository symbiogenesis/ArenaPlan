# SPDX-License-Identifier: Apache-2.0
cmake_minimum_required(VERSION 3.18)
project(ArenaPlan LANGUAGES C)

if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8)
  message(FATAL_ERROR "ArenaPlan requires a 64-bit target")
endif()

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)
add_library(arenaplan STATIC
  generated/first_fit.c
  generated/sweep.c
  generated/subset.c
  generated/finite.c)
target_include_directories(arenaplan PUBLIC include)
# HoldFast parenthesizes every comparison in its C output.
if(CMAKE_C_COMPILER_ID MATCHES "Clang")
  target_compile_options(arenaplan PRIVATE -Wno-parentheses-equality)
endif()

if(SKBUILD)
  find_package(Python 3.15 REQUIRED COMPONENTS Interpreter Development.Module)
  set_target_properties(arenaplan PROPERTIES POSITION_INDEPENDENT_CODE ON)
  Python_add_library(arenaplan_python MODULE WITH_SOABI bindings/python/module.c)
  target_link_libraries(arenaplan_python PRIVATE arenaplan)
  set_target_properties(arenaplan_python PROPERTIES OUTPUT_NAME arenaplan ARCHIVE_OUTPUT_NAME arenaplan_python)
  install(TARGETS arenaplan_python LIBRARY DESTINATION .)
else()
  include(GNUInstallDirs)
  install(TARGETS arenaplan ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR})
  install(FILES include/arenaplan.h DESTINATION ${CMAKE_INSTALL_INCLUDEDIR})
  include(CTest)
  if(BUILD_TESTING)
    add_executable(arenaplan_tests tests/native.c)
    target_link_libraries(arenaplan_tests PRIVATE arenaplan)
    add_test(NAME kernels COMMAND arenaplan_tests)
    add_executable(pipeline examples/pipeline.c)
    target_link_libraries(pipeline PRIVATE arenaplan)
    add_test(NAME pipeline COMMAND pipeline)
    set_tests_properties(pipeline PROPERTIES PASS_REGULAR_EXPRESSION "decode=0 filter=4 encode=0")
  endif()
endif()
