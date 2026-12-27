// SPDX-License-Identifier: Apache-2.0
// Transmitter pin, specs/gateware.md section 2.6. The last register is in the I/O cell and
// runs on clk_fast, because clk_sys has too much jitter (specs/clocking_cdr.md section 2.1).
`default_nettype none

module or25_tx_io (
    input  wire clk_fast,
    input  wire clk_sys,
    input  wire tx_ui,
    output wire pin_tx
);
    // One register per clock, so that the way to the pin has a whole clk_fast period
    (* keep *) logic ui_sys, ui_fast;
    wire unused_in0, unused_in1;

    // Dark from power-up. Verilator rejects always_ff together with an initial value.
    initial ui_sys = 1'b0;
    initial ui_fast = 1'b0;
    always @(posedge clk_sys) ui_sys <= tx_ui;
    always @(posedge clk_fast) ui_fast <= ui_sys;

    SB_IO #(
        .PIN_TYPE(6'b0101_01)
    ) io_tx (
        .PACKAGE_PIN(pin_tx),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(clk_fast),
        .OUTPUT_ENABLE(1'b1),
        .D_OUT_0(ui_fast),
        .D_OUT_1(1'b0),
        .D_IN_0(unused_in0),
        .D_IN_1(unused_in1)
    );
endmodule

`default_nettype wire
