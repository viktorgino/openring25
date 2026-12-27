# SPDX-License-Identifier: MIT
# Tests of the driver against the gateware, specs/host_driver.md section 11.

get_filename_component(REPO_ROOT ${PROJECT_SOURCE_DIR}/.. ABSOLUTE)
find_package(Python3 REQUIRED COMPONENTS Interpreter)

include(FetchContent)
FetchContent_Declare(
  Catch2
  URL https://github.com/catchorg/Catch2/archive/refs/tags/v3.8.1.tar.gz
  URL_HASH SHA256=18b3f70ac80fccc340d8c6ff0f339b2ae64944782f8d2fca2bd705cf47cadb79
  FIND_PACKAGE_ARGS 3)
FetchContent_MakeAvailable(Catch2)

# ---- Frames from the reference model ----
set(VECTORS ${CMAKE_CURRENT_BINARY_DIR}/generated/vectors.hpp)
file(MAKE_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}/generated)
file(GLOB MODEL CONFIGURE_DEPENDS ${REPO_ROOT}/ref_model/or25_ref/*.py)
add_custom_command(
  OUTPUT ${VECTORS}
  COMMAND Python3::Interpreter ${CMAKE_CURRENT_SOURCE_DIR}/make_vectors.py ${VECTORS}
  DEPENDS make_vectors.py ${MODEL} ${REPO_ROOT}/specs/frame_format.yaml
  VERBATIM)

# ---- The gateware ----
if(NOT DEFINED ENV{VERILATOR_ROOT} AND NOT VERILATOR_ROOT)
  find_program(VERILATOR NAMES verilator_bin verilator REQUIRED)  # verilator itself is a Perl script
  execute_process(
    COMMAND ${VERILATOR} --getenv VERILATOR_ROOT
    OUTPUT_VARIABLE VERILATOR_ROOT OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
endif()
find_package(verilator REQUIRED HINTS ${VERILATOR_ROOT} $ENV{VERILATOR_ROOT})

file(GLOB_RECURSE RTL_FILES CONFIGURE_DEPENDS ${REPO_ROOT}/rtl/*.sv)
execute_process(
  COMMAND ${Python3_EXECUTABLE} ${REPO_ROOT}/scripts/rtl_sources.py
  OUTPUT_VARIABLE RTL COMMAND_ERROR_IS_FATAL ANY)
string(STRIP "${RTL}" RTL)
string(REPLACE "\n" ";" RTL "${RTL}")
list(TRANSFORM RTL PREPEND ${REPO_ROOT}/)
set(CELLS
  sim/SB_HFOSC.sv
  sim/SB_PLL40_2F_CORE.sv
  ${REPO_ROOT}/sim/models/ice40/SB_DFF.sv
  ${REPO_ROOT}/sim/models/ice40/SB_IO.sv
  ${REPO_ROOT}/sim/models/ice40/SB_SPRAM256KA.sv)

# One library for each build of the gateware: board.cpp is the same, but the chip is another one
foreach(ALLOW_TX 0 1)
  set(BOARD board_tx${ALLOW_TX})
  add_library(${BOARD} STATIC sim/board.cpp)
  target_link_libraries(${BOARD} PUBLIC openring25)
  target_include_directories(${BOARD} PUBLIC sim)
  verilate(${BOARD}
    SOURCES ${CELLS} ${RTL}
    TOP_MODULE or25_top
    PREFIX Vor25_top
    VERILATOR_ARGS --no-timing --pins-inout-enables -O3 -GALLOW_TX=${ALLOW_TX})
endforeach()

# ---- Tests ----
include(Catch)
function(or25_test NAME BOARD)
  add_executable(${NAME} ${ARGN} ${VECTORS})
  target_include_directories(${NAME} PRIVATE ${CMAKE_CURRENT_BINARY_DIR}/generated)
  target_link_libraries(${NAME} PRIVATE ${BOARD} Catch2::Catch2WithMain)
  target_compile_options(${NAME} PRIVATE -Wall -Wextra -Werror)
  if(MINGW)
    target_link_options(${NAME} PRIVATE -static)  # PATH often has the libraries of another MinGW
  endif()
  catch_discover_tests(${NAME} DISCOVERY_MODE PRE_TEST)
endfunction()

or25_test(test_receiver board_tx0 test_bus.cpp test_core.cpp test_receiver.cpp)
or25_test(test_transmitter board_tx1 test_transmitter.cpp)
or25_test(test_sniffer board_tx0 test_sniffer.cpp)
target_link_libraries(test_sniffer PRIVATE openring25_tools)
or25_test(test_ring board_tx1 test_ring.cpp)
target_link_libraries(test_ring PRIVATE openring25_tools)

# Some parts of the standard library throw exceptions, which a microcontroller may not have
add_test(NAME "the core needs no function that throws" COMMAND ${CMAKE_NM} -u $<TARGET_FILE:openring25>)
set_tests_properties("the core needs no function that throws" PROPERTIES FAIL_REGULAR_EXPRESSION "throw")

# The dissector needs Wireshark, which few computers have where the driver is built
find_program(TSHARK tshark)
if(TSHARK)
  add_test(NAME "the dissector shows the records of the reference model"
    COMMAND ${Python3_EXECUTABLE} ${CMAKE_CURRENT_SOURCE_DIR}/check_dissector.py ${TSHARK})
else()
  message(STATUS "The Wireshark dissector is not tested, because there is no tshark")
endif()

if(TARGET or25_sniff)
  add_test(NAME "or25_sniff explains itself" COMMAND or25_sniff --help)
  add_test(NAME "or25_sniff refuses a file that is no SPI device" COMMAND or25_sniff -d /dev/null -)
  set_tests_properties("or25_sniff refuses a file that is no SPI device" PROPERTIES
    PASS_REGULAR_EXPRESSION "or25_sniff: /dev/null: Inappropriate ioctl")
  add_test(NAME "or25_bringup explains itself" COMMAND or25_bringup --help)
  add_test(NAME "or25_bringup does not send without a permit" COMMAND or25_bringup -m /dev/null)
  set_tests_properties("or25_bringup does not send without a permit" PROPERTIES
    PASS_REGULAR_EXPRESSION "needs --only-openring25")
  add_test(NAME "or25_bringup refuses a second master" COMMAND or25_bringup --only-openring25 -m /dev/null -m /dev/zero)
  set_tests_properties("or25_bringup refuses a second master" PROPERTIES PASS_REGULAR_EXPRESSION "only one master")
  add_test(NAME "or25_bringup refuses a file that is no SPI device" COMMAND or25_bringup -t 2h -l /dev/null)
  set_tests_properties("or25_bringup refuses a file that is no SPI device" PROPERTIES
    PASS_REGULAR_EXPRESSION "or25_bringup: /dev/null: Inappropriate ioctl")
endif()
