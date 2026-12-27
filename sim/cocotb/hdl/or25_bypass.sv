// SPDX-License-Identifier: Apache-2.0
// The way from the receiver pin to the transmitter pin, for test_io.py.
`default_nettype none

module or25_bypass (
    input  wire       clk_fast,
    input  wire       clk_sys,
    inout  wire       pin_rx,
    input  wire [1:0] mode,
    input  wire       tx_ui,
    output wire       pin_tx
);
    wire       fast_rise, fast_fall, unused_test;
    wire [3:0] unused_rx_q;

    or25_rx_io rx_io (
        .clk_fast, .clk_sys, .pin_rx, .rx_q(unused_rx_q), .fast_rise, .fast_fall,
        .pin_test(unused_test)
    );
    or25_tx_io tx_io (
        .clk_fast, .clk_sys, .mode, .tx_ui, .fast_rise, .fast_fall, .pin_tx
    );
endmodule

`default_nettype wire
