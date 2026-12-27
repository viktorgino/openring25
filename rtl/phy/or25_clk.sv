// SPDX-License-Identifier: Apache-2.0
// Clock generation from a reference of 512 fs, specs/clocking_cdr.md section 2.2:
// clk_fast = 2048 fs and clk_sys = 1024 fs with aligned edges.
`default_nettype none

module or25_clk (
    input  wire clk_ref,
    output wire clk_fast,
    output wire clk_sys,
    output wire pll_lock
);
    wire unused_core_a, unused_core_b, unused_sdo;

    // The CORE version, because clk_ref does not enter on the PLL's own pin
    SB_PLL40_2F_CORE #(
        .FEEDBACK_PATH("SIMPLE"),
        .PLLOUT_SELECT_PORTA("GENCLK"),
        .PLLOUT_SELECT_PORTB("GENCLK_HALF"),
        .DIVR(4'd0),
        .DIVF(7'd31),
        .DIVQ(3'd3),
        .FILTER_RANGE(3'b010)
    ) pll (
        .REFERENCECLK(clk_ref),
        .PLLOUTCOREA(unused_core_a),
        .PLLOUTGLOBALA(clk_fast),
        .PLLOUTCOREB(unused_core_b),
        .PLLOUTGLOBALB(clk_sys),
        .EXTFEEDBACK(1'b0),
        .DYNAMICDELAY(8'd0),
        .LOCK(pll_lock),
        .BYPASS(1'b0),
        .RESETB(1'b1),
        .LATCHINPUTVALUE(1'b0),
        .SDO(unused_sdo),
        .SDI(1'b0),
        .SCLK(1'b0)
    );
endmodule

`default_nettype wire
