// SPDX-License-Identifier: Apache-2.0
// Finds preambles in the recovered UIs, specs/gateware.md section 2.2.
`default_nettype none

module or25_preamble (
    input  wire        clk,
    input  wire        rst,
    input  wire  [1:0] in_n,
    input  wire  [1:0] in_ui,
    input  wire  [7:0] cfg_pre_block,
    input  wire  [7:0] cfg_pre_frame,
    input  wire  [7:0] cfg_pre_alt,
    output logic [1:0] out_n,
    output logic [1:0] out_ui,
    output logic [1:0] out_pre0,
    output logic [1:0] out_pre1
);
    // Stage 1: the last 10 UIs, newest in bit 0, and how many of them exist (up to 10)
    logic [9:0] sr;
    logic [3:0] fill;
    logic [1:0] n1, ui1;

    always_ff @(posedge clk) begin
        if (rst) begin
            sr   <= 10'd0;
            fill <= 4'd0;
            n1   <= 2'd0;
            ui1  <= 2'd0;
        end else begin
            if (in_n[1]) sr <= {sr[7:0], in_ui[0], in_ui[1]};
            else if (in_n[0]) sr <= {sr[8:0], in_ui[0]};
            if (fill < 4'd9) fill <= fill + {2'd0, in_n};
            else if (in_n != 2'd0) fill <= 4'd10;
            n1  <= in_n;
            ui1 <= in_ui & {in_n[1], in_n != 2'd0};
        end
    end

    // Stage 2: compare the windows that end with the newest UI and with the one before it.
    // After a 1, the waveform is inverted.
    logic [7:0] win_new, win_old;
    always_comb begin
        win_new = sr[7:0] ^ {8{sr[8]}};
        win_old = sr[8:1] ^ {8{sr[9]}};
    end

    logic [2:0] hit_new, hit_old;  // alternative, frame, block
    logic [1:0] n2, ui2;

    always_ff @(posedge clk) begin
        if (rst) begin
            hit_new <= 3'd0;
            hit_old <= 3'd0;
            n2      <= 2'd0;
            ui2     <= 2'd0;
        end else begin
            hit_new <= {win_new == cfg_pre_alt, win_new == cfg_pre_frame, win_new == cfg_pre_block}
                       & {3{n1 != 2'd0 && fill >= 4'd9}};
            hit_old <= {win_old == cfg_pre_alt, win_old == cfg_pre_frame, win_old == cfg_pre_block}
                       & {3{n1[1] && fill == 4'd10}};
            n2  <= n1;
            ui2 <= ui1;
        end
    end

    // Stage 3: the first match wins, in the order block, frame, alternative
    logic [1:0] pre_new, pre_old;
    always_comb begin
        pre_new = hit_new[0] ? or25_pkg::PRE_BLOCK :
                  hit_new[1] ? or25_pkg::PRE_FRAME :
                  hit_new[2] ? or25_pkg::PRE_ALT : or25_pkg::PRE_NONE;
        pre_old = hit_old[0] ? or25_pkg::PRE_BLOCK :
                  hit_old[1] ? or25_pkg::PRE_FRAME :
                  hit_old[2] ? or25_pkg::PRE_ALT : or25_pkg::PRE_NONE;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            out_n    <= 2'd0;
            out_ui   <= 2'd0;
            out_pre0 <= 2'd0;
            out_pre1 <= 2'd0;
        end else begin
            out_n    <= n2;
            out_ui   <= ui2;
            out_pre0 <= n2[1] ? pre_old : pre_new;
            out_pre1 <= n2[1] ? pre_new : 2'd0;
        end
    end
endmodule

`default_nettype wire
