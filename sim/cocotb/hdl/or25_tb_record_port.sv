// SPDX-License-Identifier: Apache-2.0
// or25_record_port in its two kinds: with block RAM and a depth that a test can fill in a short
// time, and with SPRAM, which has only one depth.
`default_nettype none

module or25_tb_record_port (
    input  wire        src_clk,
    input  wire        src_rst,
    input  wire        rec_valid,
    input  wire [31:0] rec_data,
    input  wire        rec_commit,
    input  wire [31:0] rec_header,
    input  wire        rec_abort,
    input  wire        clk,
    input  wire        rst,
    output wire [31:0] word,
    input  wire        taken,
    output wire  [6:0] level,
    output wire        dropped
);
    or25_record_port #(.ADDR_BITS(6), .USE_SPRAM(0)) record_port (
        .src_clk, .src_rst, .rec_valid, .rec_data, .rec_commit, .rec_header, .rec_abort,
        .clk, .rst, .word, .taken, .level, .dropped
    );
endmodule

module or25_tb_record_port_spram (
    input  wire        src_clk,
    input  wire        src_rst,
    input  wire        rec_valid,
    input  wire [31:0] rec_data,
    input  wire        rec_commit,
    input  wire [31:0] rec_header,
    input  wire        rec_abort,
    input  wire        clk,
    input  wire        rst,
    output wire [31:0] word,
    input  wire        taken,
    output wire [14:0] level,
    output wire        dropped
);
    or25_record_port #(.ADDR_BITS(14), .USE_SPRAM(1)) record_port (
        .src_clk, .src_rst, .rec_valid, .rec_data, .rec_commit, .rec_header, .rec_abort,
        .clk, .rst, .word, .taken, .level, .dropped
    );
endmodule

`default_nettype wire
