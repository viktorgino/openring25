// SPDX-License-Identifier: Apache-2.0
// or25_tx_frame with the start of a frame made from ui_cnt, as or25_pfd does.
`default_nettype none

module or25_tb_tx_frame (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    input  wire  [9:0] ui_cnt,
    input  wire  [7:0] cfg_pre_block,
    input  wire  [7:0] cfg_pre_frame,
    input  wire  [7:0] cfg_pre_alt,
    input  wire        cfg_msb_first,
    input  wire        cfg_parity_bd,
    input  wire  [1:0] pre_type,
    input  wire  [3:0] bd,
    input  wire  [6:0] status,
    output wire        byte_req,
    output wire  [5:0] byte_idx,
    input  wire  [7:0] byte_data,
    output wire        tx_ui
);
    wire ui_start = ui_cnt == 10'd0;
    or25_tx_frame dut (.*);
endmodule

`default_nettype wire
