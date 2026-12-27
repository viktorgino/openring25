// SPDX-License-Identifier: Apache-2.0
// Records on their way from clk_sys to the host, specs/gateware.md section 6.3.
//
// The level is the number of all words so far that could be read, counted on clk_sys, minus the
// number of words the host has taken. The first number can only be too old, so too low, and a
// word that is taken counts at once. So the level never promises too much.
`default_nettype none

module or25_record_port #(
    parameter int ADDR_BITS = 9,
    parameter int USE_SPRAM = 0
) (
    // clk_sys side
    input  wire                src_clk,
    input  wire                src_rst,
    input  wire                rec_valid,
    input  wire  [31:0]        rec_data,
    input  wire                rec_commit,
    input  wire  [31:0]        rec_header,
    input  wire                rec_abort,
    // clk_host side
    input  wire                clk,
    input  wire                rst,
    output logic [31:0]        word,
    input  wire                taken,
    output logic [ADDR_BITS:0] level,
    output logic               dropped
);
    localparam logic [ADDR_BITS:0] ONE = 1;

    // ---- Words ----
    logic               src_dropped, src_valid, src_ready, move;
    logic [31:0]        src_word, dst_word;
    logic [ADDR_BITS:0] src_level;
    logic               dst_valid;

    // Both sides of a move stay ready until it is done, so it can be decided one cycle before.
    // This keeps the logic of the two FIFOs apart.
    always_ff @(posedge src_clk) move <= !src_rst && src_valid && src_ready && !move;

    or25_record_fifo #(.ADDR_BITS(ADDR_BITS), .USE_SPRAM(USE_SPRAM)) records (
        .clk(src_clk), .rst(src_rst),
        .wr_valid(rec_valid), .wr_data(rec_data), .wr_commit(rec_commit),
        .wr_header(rec_header), .wr_abort(rec_abort), .dropped(src_dropped),
        .rd_valid(src_valid), .rd_data(src_word), .rd_ready(move), .level(src_level)
    );
    // A new word needs less than 1 us through this one, so 4 places are enough
    or25_async_fifo #(.WIDTH(32), .ADDR_BITS(2)) crossing (
        .wr_clk(src_clk), .wr_rst(src_rst),
        .wr_valid(move), .wr_data(src_word), .wr_ready(src_ready),
        .rd_clk(clk), .rd_rst(rst),
        .rd_valid(dst_valid), .rd_data(dst_word), .rd_ready(taken)
    );
    always_comb word = dst_word & {32{dst_valid}};

    or25_sync_pulse sync_dropped (
        .src_clk, .src_rst, .src_pulse(src_dropped), .dst_clk(clk), .dst_rst(rst),
        .dst_pulse(dropped)
    );

    // ---- Words so far ----
    // src_level may be 8 cycles late, so src_level + moved is right only if no word was moved in
    // the last 8 cycles. 16 cycles also are the least time between two words for or25_sync_word.
    logic [ADDR_BITS:0] moved;       // words that have left the record FIFO
    logic [3:0]         quiet;       // cycles since the last one
    logic               count_valid;

    always_comb count_valid = quiet == 4'd15 && !move;

    always_ff @(posedge src_clk) begin
        if (src_rst) begin
            moved <= '0;
            quiet <= 4'd0;
        end else if (move) begin
            moved <= moved + ONE;
            quiet <= 4'd0;
        end else begin
            quiet <= quiet + 4'd1;
        end
    end

    logic [ADDR_BITS:0] words_in;    // stays the same between two updates
    logic               unused_valid;

    or25_sync_word #(.WIDTH(ADDR_BITS + 1)) sync_count (
        .src_clk, .src_rst, .src_valid(count_valid), .src_data(src_level + moved),
        .dst_clk(clk), .dst_rst(rst), .dst_valid(unused_valid), .dst_data(words_in)
    );

    // ---- Level ----
    logic [ADDR_BITS:0] words_out, next_level;
    logic               take, too_early;

    always_comb begin
        take       = dst_valid && taken;
        next_level = words_in - words_out - {{ADDR_BITS{1'b0}}, take};
        // A word can be taken before words_in counts it. The difference is then just below 0.
        too_early  = next_level[ADDR_BITS -: 2] == 2'b11;
    end

    always_ff @(posedge clk) begin
        if (rst) words_out <= '0;
        else if (take) words_out <= words_out + ONE;
        if (rst || too_early) level <= '0;
        else level <= next_level;
    end
endmodule

`default_nettype wire
