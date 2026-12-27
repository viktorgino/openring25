# SPDX-License-Identifier: MIT
cmake_minimum_required(VERSION 3.24)
project(openring25 VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_library(openring25 src/bus.cpp src/node.cpp src/node_table.cpp src/records.cpp src/slots.cpp)
target_include_directories(openring25 PUBLIC include)
target_compile_features(openring25 PUBLIC cxx_std_20)
# The core must also work on small microcontrollers
target_compile_options(openring25 PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-exceptions -fno-rtti)

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  add_library(openring25_spidev src/spidev.cpp)
  target_link_libraries(openring25_spidev PUBLIC openring25)
  target_compile_options(openring25_spidev PRIVATE -Wall -Wextra -Wpedantic -Werror -fno-exceptions -fno-rtti)
endif()

option(OR25_BUILD_TOOLS "Build the programs for a PC" ${PROJECT_IS_TOP_LEVEL})
option(OR25_BUILD_TESTS "Build the tests, which need Verilator and Python" ${PROJECT_IS_TOP_LEVEL})
if(OR25_BUILD_TOOLS OR OR25_BUILD_TESTS)
  add_subdirectory(tools)
endif()
if(OR25_BUILD_TESTS)
  enable_testing()
  add_subdirectory(tests)
endif()
