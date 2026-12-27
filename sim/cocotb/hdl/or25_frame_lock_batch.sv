// SPDX-License-Identifier: Apache-2.0
// or25_frame_lock with or25_batch at its ports, for test_frame_lock.py.
`default_nettype none

module or25_frame_lock_batch (
    input wire       rst,
    input wire [3:0] cfg_k_lock,
    input wire [3:0] cfg_k_loss,
    input wire [7:0] cfg_los_timeout,
    input wire       cfg_msb_first,
    input wire       cfg_parity_bd
);
    wire       clk;
    wire [1:0] in_n, in_ui, in_pre0, in_pre1;
    wire [1:0] state, pos_n, pos_ui, frame_pre;
    wire       locked, checkpoint, lost, byte_valid, frame_end, frame_bmc_ok, frame_parity_ok;
    wire [9:0] pos_cnt;
    wire [5:0] byte_idx;
    wire [7:0] byte_data;
    wire [3:0] frame_bd;

    // Same order as FRAME_LOCK_INPUTS and FRAME_LOCK_OUTPUTS in or25_framing.py
    or25_batch #(
        .IN (8),
        .OUT(43)
    ) batch (
        .clk, .rst,
        .in({in_n, in_ui, in_pre0, in_pre1}),
        .out({state, locked, checkpoint, lost, pos_n, pos_ui, pos_cnt,
              byte_valid, byte_idx, byte_data,
              frame_end, frame_pre, frame_bmc_ok, frame_parity_ok, frame_bd})
    );

    or25_frame_lock dut (
        .clk, .rst, .in_n, .in_ui, .in_pre0, .in_pre1,
        .cfg_k_lock, .cfg_k_loss, .cfg_los_timeout, .cfg_msb_first, .cfg_parity_bd,
        .state, .locked, .checkpoint, .lost, .pos_n, .pos_ui, .pos_cnt,
        .byte_valid, .byte_idx, .byte_data,
        .frame_end, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd
    );
endmodule

`default_nettype wire
