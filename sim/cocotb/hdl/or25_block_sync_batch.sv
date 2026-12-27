// SPDX-License-Identifier: Apache-2.0
// or25_block_sync with or25_batch at its ports, for test_block_sync.py.
`default_nettype none

module or25_block_sync_batch (
    input wire        rst,
    input wire  [3:0] cfg_k_miss,
    input wire [15:0] cfg_crc_poly,
    input wire [15:0] cfg_crc_init,
    input wire [15:0] cfg_crc_xorout,
    input wire        cfg_crc_refin,
    input wire        cfg_crc_refout,
    input wire  [4:0] cfg_crc_first,
    input wire  [4:0] cfg_crc_last
);
    wire        clk;
    wire        byte_valid, frame_end, lost, frame_bmc_ok, frame_parity_ok;
    wire  [5:0] byte_idx;
    wire  [7:0] byte_data;
    wire  [1:0] frame_pre;
    wire        block_locked, wr_valid, blk_valid, blk_crc_ok, align_err, block_err, start_miss;
    wire  [3:0] frame_index;
    wire  [4:0] wr_idx;
    wire  [7:0] wr_data;
    wire [15:0] blk_err_mask;

    // Same order as BLOCK_INPUTS and BLOCK_OUTPUTS in or25_framing.py
    or25_batch #(
        .IN (21),
        .OUT(40)
    ) batch (
        .clk, .rst,
        .in({byte_valid, byte_idx, byte_data, frame_end, lost, frame_pre, frame_bmc_ok,
             frame_parity_ok}),
        .out({block_locked, frame_index, wr_valid, wr_idx, wr_data, blk_valid, blk_err_mask,
              blk_crc_ok, align_err, block_err, start_miss})
    );

    or25_block_sync dut (
        .clk, .rst, .byte_valid, .byte_idx, .byte_data, .frame_end, .lost, .frame_pre,
        .frame_bmc_ok, .frame_parity_ok,
        .cfg_k_miss, .cfg_crc_poly, .cfg_crc_init, .cfg_crc_xorout, .cfg_crc_refin,
        .cfg_crc_refout, .cfg_crc_first, .cfg_crc_last,
        .block_locked, .frame_index, .wr_valid, .wr_idx, .wr_data,
        .blk_valid, .blk_err_mask, .blk_crc_ok, .align_err, .block_err, .start_miss
    );
endmodule

`default_nettype wire
