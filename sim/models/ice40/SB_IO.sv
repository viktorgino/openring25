// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only. Written from
// the public Lattice documentation. Covers the pin types that OpenRing25 uses and stops the
// simulation for others.

module SB_IO #(
    parameter logic [5:0] PIN_TYPE = 6'b000000,
    parameter logic PULLUP = 1'b0,
    parameter logic NEG_TRIGGER = 1'b0
) (
    inout wire PACKAGE_PIN,
    input wire LATCH_INPUT_VALUE,
    input wire CLOCK_ENABLE,
    input wire INPUT_CLK,
    input wire OUTPUT_CLK,
    input wire OUTPUT_ENABLE,
    input wire D_OUT_0,
    input wire D_OUT_1,
    output wire D_IN_0,
    output wire D_IN_1
);
    logic in_rise = 1'b0;
    logic in_fall = 1'b0;
    logic out_rise = 1'b0;
    logic out_fall = 1'b0;

    always_ff @(posedge INPUT_CLK) in_rise <= PACKAGE_PIN;
    always_ff @(negedge INPUT_CLK) in_fall <= PACKAGE_PIN;
    always_ff @(posedge OUTPUT_CLK) out_rise <= D_OUT_0;
    always_ff @(negedge OUTPUT_CLK) out_fall <= D_OUT_1;

    // PIN_TYPE[1:0]: 00 registered (DDR) input, 01 plain input
    assign D_IN_0 = PIN_TYPE[0] ? PACKAGE_PIN : in_rise;
    assign D_IN_1 = in_fall;

    // PIN_TYPE[5:2]: 0000 no output, 0100 DDR, 0101 registered, 0110 plain, 1010 plain with enable
    generate
        case (PIN_TYPE[5:2])
            4'b0000: begin : g_none
                assign PACKAGE_PIN = 1'bz;
            end
            4'b0100: begin : g_ddr
                // Late by two delta cycles, so that the registers have their new values. Without
                // this, a zero-width glitch reaches a second node that samples at that moment.
                logic clk_1 = 1'b0, clk_2 = 1'b0;
                always @(OUTPUT_CLK) clk_1 <= OUTPUT_CLK;
                always @(clk_1) clk_2 <= clk_1;
                assign PACKAGE_PIN = clk_2 ? out_rise : out_fall;
            end
            4'b0101: begin : g_reg
                assign PACKAGE_PIN = out_rise;
            end
            4'b0110: begin : g_plain
                assign PACKAGE_PIN = D_OUT_0;
            end
            4'b1010: begin : g_enable
                assign PACKAGE_PIN = OUTPUT_ENABLE ? D_OUT_0 : 1'bz;
            end
            default: begin : g_unknown
                initial $fatal(1, "SB_IO: PIN_TYPE %b is not modelled", PIN_TYPE);
            end
        endcase
    endgenerate

    initial if (PIN_TYPE[1] || PULLUP || NEG_TRIGGER) $fatal(1, "SB_IO: option not modelled");

    wire unused = &{1'b0, LATCH_INPUT_VALUE, CLOCK_ENABLE};
endmodule
