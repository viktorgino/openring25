# SPDX-License-Identifier: MIT
# Programs for a PC. Unlike the core they use the whole standard library.

add_library(openring25_tools STATIC capture_file.cpp names.cpp ring_test.cpp sniffer.cpp)
target_link_libraries(openring25_tools PUBLIC openring25)
target_include_directories(openring25_tools PUBLIC .)
target_compile_options(openring25_tools PRIVATE -Wall -Wextra -Wpedantic -Werror)

if(TARGET openring25_spidev AND OR25_BUILD_TOOLS)
  foreach(PROGRAM or25_sniff or25_bringup)
    add_executable(${PROGRAM} ${PROGRAM}.cpp)
    target_link_libraries(${PROGRAM} PRIVATE openring25_tools openring25_spidev)
    target_compile_options(${PROGRAM} PRIVATE -Wall -Wextra -Wpedantic -Werror)
  endforeach()
endif()
