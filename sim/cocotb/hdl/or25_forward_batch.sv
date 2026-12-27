// SPDX-License-Identifier: Apache-2.0
// or25_forward with or25_batch at its ports and an answer to its requests, for
// test_forward_rtl.py.
`default_nettype none

module or25_forward_batch (
    input wire       rst,
    input wire [7:0] cfg_pre_frame,
    input wire       cfg_msb_first,
    input wire       cfg_parity_bd
);
    wire        clk;
    wire        en, locked;
    wire  [9:0] ui_cnt, pos_cnt;
    wire  [1:0] pos_n, pos_ui;
    wire [15:0] tag;
    wire        tx_ui, forwarding, ins_req;
    wire  [5:0] ins_idx;

    // Same order as INPUTS and OUTPUTS in test_forward_rtl.py
    or25_batch #(
        .IN (42),
        .OUT(9)
    ) batch (
        .clk, .rst,
        .in({en, ui_cnt, locked, pos_n, pos_ui, pos_cnt, tag}),
        .out({tx_ui, forwarding, ins_req, ins_idx})
    );

    // Mask and data for a byte follow from its number and the tag of the frame, with the same
    // formula as in the test. Tag 0 changes nothing.
    function automatic logic [15:0] answer(input logic [15:0] t, input logic [5:0] idx);
        logic [15:0] h;
        h = (t ^ {10'd0, idx}) * 16'd40503;
        h = (h ^ (h >> 7)) * 16'd30011;
        answer = t == 16'd0 ? 16'd0 : h ^ (h >> 9);
    endfunction

    // The answer is there for one clock edge only, the second one after the request
    logic        req1, req2;
    logic [15:0] answer1, answer2, noise;
    always @(negedge clk) begin
        req1    <= ins_req && !rst;
        answer1 <= answer(tag, ins_idx);
        req2    <= req1 && !rst;
        answer2 <= answer1;
        noise   <= rst ? 16'd1 : {noise[14:0], noise[15] ^ noise[13] ^ noise[12] ^ noise[10]};
    end
    // Beside that edge the answer is wrong in at least one bit that the mask selects
    wire [15:0] wrong = {noise[15:8] | 8'h10 << noise[1:0], ~answer2[7:0]};
    wire [15:0] ins = req2 ? answer2 : wrong;

    or25_forward dut (
        .clk, .rst, .en, .ui_cnt, .ui_start(ui_cnt == 10'd0), .locked, .pos_n, .pos_ui, .pos_cnt,
        .cfg_pre_frame, .cfg_msb_first, .cfg_parity_bd,
        .ins_req, .ins_idx, .ins_mask(ins[15:8]), .ins_data(ins[7:0]), .forwarding, .tx_ui
    );
endmodule

`default_nettype wire
