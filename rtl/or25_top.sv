// SPDX-License-Identifier: Apache-2.0
// Top level for iCESugar with the PHY add-on, specs/gateware.md section 3. So far it receives
// and shows with the LEDs what it sees. It does not set up the Si5351A yet, so clk_ref must be
// started by something else. Port names and pins: hw/pins.pcf.
`default_nettype none

module or25_top (
    // PHY add-on
    inout  wire fot_rx,  // only read: the port of the I/O cell is an inout
    input  wire fot_rx_status,
    output wire fot_tx,
    output wire rx_test,
    input  wire clk_ref,
    inout  wire i2c_scl,
    inout  wire i2c_sda,
    // Host SPI
    input  wire hspi_cs_n,
    input  wire hspi_sck,
    input  wire hspi_mosi,
    inout  wire hspi_miso,
    output wire hspi_irq_n,
    // I2S
    output wire i2s_lrclk,
    output wire i2s_sdout,
    input  wire i2s_sdin,
    output wire i2s_bclk,
    output wire i2s_mclk,
    // On the FPGA board
    output wire led_red_n,
    output wire led_green_n,
    output wire uart_tx,
    input  wire uart_rx
);
    // ---- Parts that do not exist yet ----
    // A constant, not a transmitter with a constant input: nothing in this design can light up
    // a ring while wire-level values are only assumed (specs/SOURCES.md section 1, rule 4)
    assign fot_tx     = 1'b0;
    assign hspi_irq_n = 1'b1;
    assign uart_tx    = 1'b1;
    assign i2s_lrclk  = 1'b0;
    assign i2s_sdout  = 1'b0;
    assign i2s_bclk   = 1'b0;
    assign i2s_mclk   = 1'b0;

    // Released pins need a cell of their own: Yosys turns a plain 1'bz into a driven 0
    wire [1:0] unused_miso;
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_miso (
        .PACKAGE_PIN(hspi_miso),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(1'b0),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(unused_miso[0]),
        .D_IN_1(unused_miso[1])
    );

    wire [3:0] unused_i2c;
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_scl (
        .PACKAGE_PIN(i2c_scl),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(1'b0),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(unused_i2c[0]),
        .D_IN_1(unused_i2c[1])
    );
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_sda (
        .PACKAGE_PIN(i2c_sda),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(1'b0),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(unused_i2c[2]),
        .D_IN_1(unused_i2c[3])
    );

    // ---- Clocks and reset ----
    wire clk_fast, clk_sys, pll_lock;
    or25_clk clocks (
        .clk_ref, .clk_fast, .clk_sys, .pll_lock
    );

    // Without a lock the reset starts at once, because clk_sys may have stopped. It is on from
    // power-up and lasts for the first cycles of clk_sys after the lock.
    logic [2:0] running;
    logic       rst;
    initial running = 3'd0;
    always @(posedge clk_sys or negedge pll_lock) begin  // always_ff allows no initial value
        if (!pll_lock) running <= 3'd0;
        else running <= {running[1:0], 1'b1};
    end
    always_comb rst = !running[2];

    // ---- Receive path ----
    logic [3:0] rx_q;
    logic [1:0] cdr_n, cdr_ui, pre0, pre1;
    logic       unused_fast_rise, unused_fast_fall;
    logic       unused_early, unused_late, unused_jog;
    logic [1:0] unused_n, unused_ui;

    or25_rx_io rx_io (
        .clk_fast, .clk_sys, .pin_rx(fot_rx), .rx_q,
        .fast_rise(unused_fast_rise), .fast_fall(unused_fast_fall), .pin_test(rx_test)
    );
    or25_cdr cdr (
        .clk(clk_sys), .rst, .rx_q,
        .cfg_n_cdr(or25_pkg::DEF_N_CDR), .cfg_n_viol(or25_pkg::DEF_N_VIOL),
        .ui_n(cdr_n), .ui(cdr_ui),
        .early(unused_early), .late(unused_late), .jog(unused_jog)
    );
    or25_preamble preamble (
        .clk(clk_sys), .rst, .in_n(cdr_n), .in_ui(cdr_ui),
        .cfg_pre_block(or25_pkg::DEF_PRE_BLOCK), .cfg_pre_frame(or25_pkg::DEF_PRE_FRAME),
        .cfg_pre_alt(or25_pkg::DEF_PRE_ALT),
        .out_n(unused_n), .out_ui(unused_ui), .out_pre0(pre0), .out_pre1(pre1)
    );

    // ---- LEDs ----
    // Preambles come every 1024 cycles. The green LED stays on for 4096 cycles after each one.
    logic [12:0] pre_timer;  // top bit: a preamble was there recently
    logic [1:0]  dark_sync;  // fot_rx_status is low while light is received
    always_ff @(posedge clk_sys) begin
        dark_sync <= {dark_sync[0], fot_rx_status};
        if (rst) pre_timer <= 13'd0;
        else if (pre0 != 2'd0 || pre1 != 2'd0) pre_timer <= 13'h1FFF;
        else if (pre_timer[12]) pre_timer <= pre_timer - 13'd1;
    end

    // The reset switches both LEDs off even if clk_sys has stopped. The two pins are open drain
    // in hardware, so a 1 means "released". nextpnr-ice40 has no SB_IO_OD cell.
    assign led_green_n = rst || !pre_timer[12];
    assign led_red_n   = rst || !dark_sync[1];

    wire unused_inputs = &{1'b0, hspi_cs_n, hspi_sck, hspi_mosi, i2s_sdin, uart_rx};
endmodule

`default_nettype wire
