// SPDX-License-Identifier: MIT
// Stand-in for the PLL. board.cpp drives clk_a, clk_b and locked from the frequency of the clock
// chip. Only for port A = 4 x reference and port B = port A / 2.
`default_nettype none

module SB_PLL40_2F_CORE #(
    parameter FEEDBACK_PATH = "SIMPLE",
    parameter PLLOUT_SELECT_PORTA = "GENCLK",
    parameter PLLOUT_SELECT_PORTB = "GENCLK",
    parameter logic [3:0] DIVR = 4'd0,
    parameter logic [6:0] DIVF = 7'd0,
    parameter logic [2:0] DIVQ = 3'd0,
    parameter logic [2:0] FILTER_RANGE = 3'd0
) (
    input  wire       REFERENCECLK,
    output wire       PLLOUTCOREA,
    output wire       PLLOUTGLOBALA,
    output wire       PLLOUTCOREB,
    output wire       PLLOUTGLOBALB,
    input  wire       EXTFEEDBACK,
    input  wire [7:0] DYNAMICDELAY,
    output wire       LOCK,
    input  wire       BYPASS,
    input  wire       RESETB,
    input  wire       LATCHINPUTVALUE,
    output wire       SDO,
    input  wire       SDI,
    input  wire       SCLK
);
    logic clk_a   /*verilator public_flat_rw*/ = 1'b0;
    logic clk_b   /*verilator public_flat_rw*/ = 1'b0;
    logic locked  /*verilator public_flat_rw*/ = 1'b0;

    assign PLLOUTCOREA   = clk_a;
    assign PLLOUTGLOBALA = clk_a;
    assign PLLOUTCOREB   = clk_b;
    assign PLLOUTGLOBALB = clk_b;
    assign LOCK          = locked;
    assign SDO           = 1'b0;

    initial
        if (FEEDBACK_PATH != "SIMPLE" || PLLOUT_SELECT_PORTA != "GENCLK" ||
            PLLOUT_SELECT_PORTB != "GENCLK_HALF" || DIVR != 4'd0 || DIVF != 7'd31 ||
            DIVQ != 3'd3 || FILTER_RANGE != 3'd2)
            $fatal(1, "SB_PLL40_2F_CORE: settings not modelled");

    wire unused = &{1'b0, REFERENCECLK, EXTFEEDBACK, DYNAMICDELAY, BYPASS, RESETB,
                    LATCHINPUTVALUE, SDI, SCLK};
endmodule

`default_nettype wire
