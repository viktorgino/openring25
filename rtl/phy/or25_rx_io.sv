// SPDX-License-Identifier: Apache-2.0
// Receiver pin: 4 samples per UI with a DDR input cell, specs/gateware.md section 2.6.
`default_nettype none

module or25_rx_io (
    input  wire        clk_fast,
    input  wire        clk_sys,
    inout  wire        pin_rx,  // only read: the port of the cell is an inout
    output logic [3:0] rx_q,
    output wire        fast_rise,  // the same samples in pairs, for the bypass
    output wire        fast_fall,
    output wire        pin_test
);
    // In all cells, 1'bz marks a clock input as not connected. A constant 0 would take up a
    // global clock net.
    wire rise0, fall0;  // sample at the rising edge and at the falling edge after it
    wire unused_test_in0, unused_test_in1;

    SB_IO #(
        .PIN_TYPE(6'b0000_00)
    ) io_rx (
        .PACKAGE_PIN(pin_rx),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(clk_fast),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(1'b0),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(rise0),
        .D_IN_1(fall0)
    );

    // The falling-edge sample has only half a period to reach its first register. The fixed
    // place next to pin 46 makes that independent of the placer.
    logic rise1, rise2, fall2;
    wire  fall1;
    (* BEL = "X5/Y1/lc0" *)
    SB_DFF fall1_reg (
        .C(clk_fast),
        .D(fall0),
        .Q(fall1)
    );
    always_ff @(posedge clk_fast) begin
        rise1 <= rise0;
        rise2 <= rise1;
        fall2 <= fall1;
    end
    always_ff @(posedge clk_sys) rx_q <= {rise2, fall2, rise1, fall1};

    assign fast_rise = rise1;
    assign fast_fall = fall1;

    // Copy for the test pin. The cell takes the second value of a pair half a period after the
    // first one, when the registers here have already moved on, so that value needs one register
    // more. It has a fixed place next to pin 45 for the same reason as above.
    (* keep *) logic test_rise0, test_fall0;
    wire test_fall1;
    always_ff @(posedge clk_fast) begin
        test_rise0 <= rise2;
        test_fall0 <= fall2;
    end
    (* BEL = "X7/Y1/lc0" *)
    SB_DFF test_fall1_reg (
        .C(clk_fast),
        .D(test_fall0),
        .Q(test_fall1)
    );

    SB_IO #(
        .PIN_TYPE(6'b0100_01)
    ) io_test (
        .PACKAGE_PIN(pin_test),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(clk_fast),
        .OUTPUT_ENABLE(1'b1),
        .D_OUT_0(test_rise0),
        .D_OUT_1(test_fall1),
        .D_IN_0(unused_test_in0),
        .D_IN_1(unused_test_in1)
    );
endmodule

`default_nettype wire
