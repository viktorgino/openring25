// SPDX-License-Identifier: Apache-2.0
// or25_master_source with the real or25_tx_frame, and stand-ins for or25_frame_buffer and
// or25_slot_tx that give X whenever their contracts allow any value.
`default_nettype none

module or25_tb_master_source (
    input  wire          clk,
    input  wire          rst,
    input  wire          en,
    input  wire    [3:0] run_bd,
    input  wire          run_pattern,
    input  wire          lock_stable,
    input  wire          jump,         // the next value of ui_cnt is jump_to
    input  wire    [9:0] jump_to,
    input  wire  [479:0] next_payload, // bytes 1 to 60 of the next frame, byte 1 on top
    input  wire  [495:0] next_mask,    // ins_mask for bytes 1 to 62
    input  wire  [495:0] next_insert,  // ins_data for bytes 1 to 62
    output logic   [9:0] ui_cnt,
    output wire    [6:0] status,
    output wire          tx_ui,
    output logic [1023:0] sent         // the last UIs sent, the newest in bit 0
);
    logic [479:0] payload;
    logic [495:0] mask, insert;
    logic   [3:0] age;                 // cycles since the tick, up to 8
    logic   [7:0] read, rd_data, ins_mask, ins_data;
    wire    [1:0] pre_type;
    wire    [3:0] bd;
    wire    [7:0] byte_data;
    wire          byte_req;
    wire    [5:0] byte_idx, rd_idx;

    always_ff @(posedge clk) begin
        if (rst) ui_cnt <= 10'd0;
        else ui_cnt <= jump ? jump_to : ui_cnt + 10'd1;
        sent <= {sent[1022:0], tx_ui};

        // Frame buffer: latency 2, and the new frame from 8 cycles after the tick on
        if (ui_cnt == 10'd0) begin
            payload <= next_payload;
            mask    <= next_mask;
            insert  <= next_insert;
        end
        if (rst || ui_cnt == 10'd0) age <= 4'd0;
        else if (age != 4'd8) age <= age + 4'd1;
        read    <= rd_idx >= 6'd1 && rd_idx <= 6'd60 ? payload[479 - 8 * (rd_idx - 1) -: 8] : 8'd0;
        rd_data <= age >= 4'd6 ? read : 8'hxx;

        // Slot source: visible after edge k + 1 for a request that is visible after edge k
        ins_mask <= byte_req ? mask[495 - 8 * (byte_idx - 1) -: 8] : 8'hxx;
        ins_data <= byte_req ? insert[495 - 8 * (byte_idx - 1) -: 8] : 8'hxx;
    end

    or25_master_source master_source (
        .clk, .rst, .en, .ui_cnt, .ui_start(ui_cnt == 10'd0), .run_bd, .run_pattern,
        .lock_stable,
        .byte_req, .byte_idx,
        .rd_idx, .rd_data, .ins_mask, .ins_data, .pre_type, .bd, .status, .byte_data
    );
    or25_tx_frame tx_frame (
        .clk, .rst, .en, .ui_cnt, .ui_start(ui_cnt == 10'd0),
        .cfg_pre_block(8'hE8), .cfg_pre_frame(8'hE2), .cfg_pre_alt(8'hE4),
        .cfg_msb_first(1'b1), .cfg_parity_bd(1'b1),
        .pre_type, .bd, .status, .byte_req, .byte_idx, .byte_data, .tx_ui
    );
endmodule

`default_nettype wire
