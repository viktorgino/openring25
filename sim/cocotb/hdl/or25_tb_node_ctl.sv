// SPDX-License-Identifier: Apache-2.0
// or25_node_ctl with both values of ALLOW_TX, the local frame counter, and a frame generator to
// see what the first frame looks like. The outputs of the module with ALLOW_TX = 0 begin with off_.
`default_nettype none

module or25_tb_node_ctl (
    input  wire        clk,
    input  wire        rst,
    input  wire  [1:0] run_role,
    input  wire        run_wake,
    input  wire        light,
    input  wire        settled,
    input  wire        loop_ready,
    input  wire        jump,        // the next value of ui_cnt is jump_to, as after an alignment
    input  wire  [9:0] jump_to,
    output logic [9:0] ui_cnt,
    output wire  [1:0] tx_mode,
    output wire        forward_en,
    output wire        master_en,
    output wire  [1:0] off_tx_mode,
    output wire        off_forward_en,
    output wire        off_master_en,
    output wire        tx_ui
);
    always_ff @(posedge clk) begin
        if (rst) ui_cnt <= 10'd0;
        else ui_cnt <= jump ? jump_to : ui_cnt + 10'd1;
    end

    or25_node_ctl #(.ALLOW_TX(1)) node_ctl (
        .clk, .rst, .run_role, .run_wake, .light, .settled, .loop_ready, .ui_start(ui_cnt == 10'd0),
        .tx_mode, .forward_en, .master_en
    );
    or25_node_ctl #(.ALLOW_TX(0)) node_ctl_off (
        .clk, .rst, .run_role, .run_wake, .light, .settled, .loop_ready, .ui_start(ui_cnt == 10'd0),
        .tx_mode(off_tx_mode), .forward_en(off_forward_en), .master_en(off_master_en)
    );
    // Stands for or25_forward too, which looks at en at the same time
    or25_tx_frame tx_frame (
        .clk, .rst, .en(forward_en || master_en), .ui_cnt, .ui_start(ui_cnt == 10'd0),
        .cfg_pre_block(8'hE8), .cfg_pre_frame(8'hE2), .cfg_pre_alt(8'hE4),
        .cfg_msb_first(1'b1), .cfg_parity_bd(1'b1),
        .pre_type(2'd2), .bd(4'd4), .status(7'd0),
        .byte_req(), .byte_idx(), .byte_data(8'd0), .tx_ui
    );
endmodule

`default_nettype wire
