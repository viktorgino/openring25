// SPDX-License-Identifier: Apache-2.0
// The crossing modules of specs/gateware.md section 6.2 side by side, with fixed widths.
`default_nettype none

module or25_tb_sync (
    input  wire        src_clk,
    input  wire        src_rst,
    input  wire        src_pulse,
    input  wire [23:0] src_data,
    input  wire        dst_clk,
    input  wire        dst_rst,
    input  wire  [7:0] bits_d,
    output wire  [7:0] bits_q,
    output wire        pulse,
    output wire [23:0] snapshot,
    output wire        word_valid,
    output wire [23:0] word_data
);
    or25_sync_bits #(.WIDTH(8)) sync_bits (.clk(dst_clk), .d(bits_d), .q(bits_q));

    or25_sync_pulse sync_pulse (
        .src_clk, .src_rst, .src_pulse, .dst_clk, .dst_rst, .dst_pulse(pulse)
    );
    or25_sync_snapshot #(.WIDTH(24)) sync_snapshot (
        .src_clk, .src_rst, .src_data, .dst_clk, .dst_rst, .dst_data(snapshot)
    );
    or25_sync_word #(.WIDTH(24)) sync_word (
        .src_clk, .src_rst, .src_valid(src_pulse), .src_data, .dst_clk, .dst_rst,
        .dst_valid(word_valid), .dst_data(word_data)
    );
endmodule

`default_nettype wire
