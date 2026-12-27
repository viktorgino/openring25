// SPDX-License-Identifier: MIT
// Stand-in for the oscillator in the FPGA. board.cpp drives osc, which is much faster than delays
// in Verilog. The ports are those of the public Lattice documentation.
`default_nettype none

module SB_HFOSC #(
    parameter CLKHF_DIV = "0b00"
) (
    input  wire CLKHFPU,
    input  wire CLKHFEN,
    output wire CLKHF
);
    logic osc  /*verilator public_flat_rw*/ = 1'b0;
    assign CLKHF = osc && CLKHFPU && CLKHFEN;

    initial if (CLKHF_DIV != "0b01") $fatal(1, "SB_HFOSC: board.cpp makes 24 MHz only");
endmodule

`default_nettype wire
