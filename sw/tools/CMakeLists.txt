# SPDX-License-Identifier: MIT
# Programs for a PC. Unlike the core they use the whole standard library.

add_library(openring25_sniffer STATIC capture_file.cpp sniffer.cpp)
target_link_libraries(openring25_sniffer PUBLIC openring25)
target_include_directories(openring25_sniffer PUBLIC .)
target_compile_options(openring25_sniffer PRIVATE -Wall -Wextra -Wpedantic -Werror)

if(TARGET openring25_spidev AND OR25_BUILD_TOOLS)
  add_executable(or25_sniff or25_sniff.cpp)
  target_link_libraries(or25_sniff PRIVATE openring25_sniffer openring25_spidev)
  target_compile_options(or25_sniff PRIVATE -Wall -Wextra -Wpedantic -Werror)
endif()
