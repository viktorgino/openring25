// SPDX-License-Identifier: Apache-2.0
// Serial audio port for I2S and TDM, specs/gateware.md section 5.3.
`default_nettype none

module or25_i2s (
    input  wire         clk,
    input  wire         rst,
    input  wire  [9:0]  ui_cnt,
    input  wire         ui_start,
    input  wire         cfg_tdm,
    input  wire         cfg_mclk_512,
    input  wire         slot_valid,
    input  wire  [2:0]  slot_idx,
    input  wire  [31:0] slot_word,
    output logic        cap_valid,
    output logic [2:0]  cap_idx,
    output logic [31:0] cap_word,
    output logic        i2s_mclk,
    output logic        i2s_bclk,
    output logic        i2s_lrclk,
    output logic        i2s_sdout,
    input  wire         i2s_sdin
);
    // ---- Position in the frame ----
    logic       tick;
    logic [7:0] m;        // number of the bit clock
    logic       new_bit;  // first cycle of a bit clock

    always_comb begin
        tick    = ui_start;
        m       = cfg_tdm ? ui_cnt[9:2] : {2'd0, ui_cnt[9:4]};
        new_bit = ui_cnt[1:0] == 2'd0 && (cfg_tdm || ui_cnt[3:2] == 2'd0);
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            i2s_mclk  <= 1'b0;
            i2s_bclk  <= 1'b0;
            i2s_lrclk <= 1'b0;
        end else begin
            i2s_mclk  <= cfg_mclk_512 ? ui_cnt[0] : ui_cnt[1];
            i2s_bclk  <= cfg_tdm ? ui_cnt[1] : ui_cnt[3];
            i2s_lrclk <= cfg_tdm ? m == 8'd0 : ui_cnt[9];
        end
    end

    // ---- Words to send ----
    // One half of the memory is filled while the other one is sent
    logic        fill;       // half to fill
    logic        fill_now;   // the same, up to date in the cycle of the tick
    logic [7:0]  got, have;  // slots with a word in the half to fill and in the one to send
    logic [31:0] send_q;
    logic        have_q;
    logic [4:0]  bit_q;
    logic [7:0]  every_4th;  // the bits that bit_q[1:0] selects, one in each group of 4
    (* ram_style = "block" *) logic [31:0] mem [0:15];

    always_comb fill_now = fill ^ tick;

    // Data starts one bit clock late. At the start of bit clock m, these registers still
    // belong to m - 1: they select bit 31 - ((m - 1) mod 32) of the right word.
    always_ff @(posedge clk) begin
        if (slot_valid) mem[{fill_now, slot_idx}] <= slot_word;
        send_q <= mem[{!fill_now, m[7:5]}];
        bit_q  <= ~m[4:0];
        for (int i = 0; i < 8; i++) every_4th[i] <= send_q[{i[2:0], bit_q[1:0]}];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            fill      <= 1'b0;
            got       <= 8'd0;
            have      <= 8'd0;
            have_q    <= 1'b0;
            i2s_sdout <= 1'b0;
        end else begin
            fill   <= fill_now;
            have_q <= have[m[7:5]];
            if (tick) begin
                have <= got;
                got  <= 8'd0;
            end
            if (slot_valid) got[slot_idx] <= 1'b1;
            if (new_bit) i2s_sdout <= have_q && every_4th[bit_q[4:2]];
        end
    end

    // ---- Received words ----
    // The last cycle of a bit clock gives the other chip the most time. It is also the cycle in
    // which m goes up, so the bit taken there is the one of m - 1.
    logic       ticked;    // a frame has begun since the reset
    logic [2:0] next_idx;  // the word after the one reported last
    logic       word_end, word_end_q;
    logic [2:0] word_idx, idx_q;

    always_comb begin
        word_end = new_bit && m[4:0] == 5'd1;
        word_idx = (m[7:5] - 3'd1) & {cfg_tdm, cfg_tdm, 1'b1};
    end

    always_ff @(posedge clk) begin
        idx_q <= word_idx;
        if (rst) begin
            ticked     <= 1'b0;
            next_idx   <= 3'd0;
            word_end_q <= 1'b0;
            cap_valid  <= 1'b0;
            cap_idx    <= 3'd0;
            cap_word   <= 32'd0;
        end else begin
            if (tick) ticked <= 1'b1;
            word_end_q <= word_end;
            if (word_end_q) cap_idx <= idx_q;
            // No word without its frame: after a reset or a jump, wait for slot 0
            cap_valid <= word_end_q && ticked && (idx_q == 3'd0 || idx_q == next_idx);
            if (cap_valid) next_idx <= cap_idx + 3'd1;
            if (new_bit) cap_word <= {cap_word[30:0], i2s_sdin};
        end
    end
endmodule

`default_nettype wire
