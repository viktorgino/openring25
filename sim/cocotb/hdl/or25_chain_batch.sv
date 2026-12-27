// SPDX-License-Identifier: Apache-2.0
// Receive path and forwarding from the samples to the transmitter, with or25_batch at its
// ports, for test_chain.py.
`default_nettype none

module or25_chain_batch (
    input wire        rst,
    input wire        cfg_msb_first,
    input wire        cfg_parity_bd,
    input wire [13:0] cfg_n_stable,
    input wire  [9:0] cfg_target_offset
);
    wire clk;

    wire [3:0] rx_q;
    wire       align, en;
    wire [1:0] cdr_n, cdr_ui, pre_n, pre_ui, pre0, pre1;
    wire       early, late, unused_jog;

    or25_cdr cdr (
        .clk, .rst, .rx_q, .cfg_n_cdr(or25_pkg::DEF_N_CDR), .cfg_n_viol(or25_pkg::DEF_N_VIOL),
        .ui_n(cdr_n), .ui(cdr_ui), .early, .late, .jog(unused_jog)
    );
    or25_preamble preamble (
        .clk, .rst, .in_n(cdr_n), .in_ui(cdr_ui),
        .cfg_pre_block(or25_pkg::DEF_PRE_BLOCK), .cfg_pre_frame(or25_pkg::DEF_PRE_FRAME),
        .cfg_pre_alt(or25_pkg::DEF_PRE_ALT),
        .out_n(pre_n), .out_ui(pre_ui), .out_pre0(pre0), .out_pre1(pre1)
    );

    wire [1:0] state, pos_n, pos_ui, frame_pre;
    wire       locked, checkpoint, lost, byte_valid, frame_end, frame_bmc_ok, frame_parity_ok;
    wire [9:0] pos_cnt;
    wire [5:0] byte_idx;
    wire [7:0] byte_data;
    wire [3:0] frame_bd;

    or25_frame_lock frame_lock (
        .clk, .rst, .in_n(pre_n), .in_ui(pre_ui), .in_pre0(pre0), .in_pre1(pre1),
        .cfg_k_lock(4'd3), .cfg_k_loss(4'd3), .cfg_los_timeout(8'd64),
        .cfg_msb_first, .cfg_parity_bd,
        .state, .locked, .checkpoint, .lost, .pos_n, .pos_ui, .pos_cnt,
        .byte_valid, .byte_idx, .byte_data,
        .frame_end, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd
    );

    wire       lock_stable, bd_valid, ring_closed;
    wire [3:0] bd;

    or25_ring_monitor ring_monitor (
        .clk, .rst, .frame_end, .lost, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd,
        .cfg_n_stable, .lock_stable, .bd_valid, .bd, .ring_closed
    );

    wire        block_locked, wr_valid, blk_valid, blk_crc_ok, align_err, block_err, start_miss;
    wire  [3:0] frame_index;
    wire  [4:0] wr_idx;
    wire  [7:0] wr_data;
    wire [15:0] blk_err_mask;

    or25_block_sync block_sync (
        .clk, .rst, .byte_valid, .byte_idx, .byte_data, .frame_end, .lost, .frame_pre,
        .frame_bmc_ok, .frame_parity_ok,
        .cfg_k_miss(4'd3), .cfg_crc_poly(16'h1021), .cfg_crc_init(16'hFFFF),
        .cfg_crc_xorout(16'h0000), .cfg_crc_refin(1'b0), .cfg_crc_refout(1'b0),
        .cfg_crc_first(5'd0), .cfg_crc_last(5'd25),
        .block_locked, .frame_index, .wr_valid, .wr_idx, .wr_data,
        .blk_valid, .blk_err_mask, .blk_crc_ok, .align_err, .block_err, .start_miss
    );

    wire  [9:0] local_cnt, unused_err;
    wire [15:0] unused_slip;
    wire        unused_err_valid, unused_slip_valid, unused_settled;
    wire        tx_ui, forwarding, unused_req, local_start;
    wire  [5:0] unused_idx;

    or25_pfd pfd (
        .clk, .rst, .locked, .checkpoint, .early, .late, .align,
        .cfg_target_offset, .cfg_settle_limit(9'd4), .cfg_settle_frames(12'd480),
        .cfg_slip_frames(12'd1024),
        .local_cnt, .local_start, .phase_err(unused_err), .phase_valid(unused_err_valid),
        .slip(unused_slip), .slip_valid(unused_slip_valid), .settled(unused_settled)
    );
    or25_forward forward (
        .clk, .rst, .en, .ui_cnt(local_cnt), .ui_start(local_start), .locked, .pos_n, .pos_ui, .pos_cnt,
        .cfg_pre_frame(or25_pkg::DEF_PRE_FRAME), .cfg_msb_first, .cfg_parity_bd,
        .ins_req(unused_req), .ins_idx(unused_idx), .ins_mask(8'h00), .ins_data(8'hFF),
        .forwarding, .tx_ui
    );

    // Same order as INPUTS and OUTPUTS in test_chain.py
    or25_batch #(
        .IN (6),
        .OUT(92)
    ) batch (
        .clk, .rst,
        .in({rx_q, align, en}),
        .out({state, locked, checkpoint, lost, pos_n, pos_ui, pos_cnt,
              byte_valid, byte_idx, byte_data,
              frame_end, frame_pre, frame_bmc_ok, frame_parity_ok, frame_bd,
              lock_stable, bd_valid, bd, ring_closed,
              block_locked, frame_index, wr_valid, wr_idx, wr_data, blk_valid, blk_err_mask,
              blk_crc_ok, align_err, block_err, start_miss,
              tx_ui, forwarding})
    );
endmodule

`default_nettype wire
