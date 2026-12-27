// SPDX-License-Identifier: Apache-2.0
// Transmitter pin with ring bypass, specs/gateware.md sections 2.6 and 2.7. The last register is
// in the I/O cell and runs on clk_fast, because clk_sys has too much jitter
// (specs/clocking_cdr.md section 2.1).
`default_nettype none

module or25_tx_io (
    input  wire       clk_fast,
    input  wire       clk_sys,
    input  wire [1:0] mode,
    input  wire       tx_ui,
    input  wire       fast_rise,
    input  wire       fast_fall,
    output wire       pin_tx
);
    // One enable per source, so that no source can get through while the mode changes.
    // One register per clock, so that the way to the pin has a whole clk_fast period.
    (* keep *) logic ui_sys, bypass_en, send_en;
    // The receiver pin is at the other end of the chip. One stage in the middle halves the way,
    // and has a fixed place, because the placer can leave it at one of the ends.
    wire half_way_rise, half_way_fall;
    (* BEL = "X12/Y15/lc0" *)
    SB_DFF half_way_rise_reg (
        .C(clk_fast),
        .D(fast_rise),
        .Q(half_way_rise)
    );
    (* BEL = "X12/Y15/lc1" *)
    SB_DFF half_way_fall_reg (
        .C(clk_fast),
        .D(fast_fall),
        .Q(half_way_fall)
    );
    (* keep *) logic out_rise, out_fall0;
    wire out_fall1;
    wire unused_in0, unused_in1;

    // Dark from power-up. Verilator rejects always_ff together with an initial value.
    initial ui_sys = 1'b0;
    initial bypass_en = 1'b0;
    initial send_en = 1'b0;
    initial out_rise = 1'b0;
    initial out_fall0 = 1'b0;
    always @(posedge clk_sys) begin
        ui_sys    <= tx_ui;
        bypass_en <= mode == 2'd1;
        send_en   <= mode == 2'd2;
    end
    always @(posedge clk_fast) begin
        out_rise  <= (bypass_en && half_way_rise) || (send_en && ui_sys);
        out_fall0 <= (bypass_en && half_way_fall) || (send_en && ui_sys);
    end

    // The cell takes the second value of a pair half a period after the first one, when out_fall0
    // has already moved on, so that value needs one register more. It has only half a period to
    // reach the cell. The fixed place next to pin 37 makes that independent of the placer.
    (* BEL = "X13/Y30/lc0" *)
    SB_DFF out_fall1_reg (
        .C(clk_fast),
        .D(out_fall0),
        .Q(out_fall1)
    );

    SB_IO #(
        .PIN_TYPE(6'b0100_01)
    ) io_tx (
        .PACKAGE_PIN(pin_tx),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(clk_fast),
        .OUTPUT_ENABLE(1'b1),
        .D_OUT_0(out_rise),
        .D_OUT_1(out_fall1),
        .D_IN_0(unused_in0),
        .D_IN_1(unused_in1)
    );
endmodule

`default_nettype wire
