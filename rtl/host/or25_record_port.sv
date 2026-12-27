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

    logic               src_dropped, dst_valid, take;
    logic [31:0]        dst_word;
    logic [ADDR_BITS:0] src_total;
    logic [ADDR_BITS:0] words_in, words_out;  // on clk

    always_comb begin
        take = dst_valid && taken;
        word = dst_word & {32{dst_valid}};
    end

    or25_sync_pulse sync_dropped (
        .src_clk, .src_rst, .src_pulse(src_dropped), .dst_clk(clk), .dst_rst(rst),
        .dst_pulse(dropped)
    );

    // ---- Words ----
    generate
        if (USE_SPRAM != 0) begin : g_spram
            // The memory has one port and belongs to clk_sys, so each word crosses on its own
            logic               src_valid, src_ready, move;
            logic [31:0]        src_word;
            logic [ADDR_BITS:0] unused_level;

            // Both sides of a move stay ready until it is done, so it can be decided one cycle
            // before. This keeps the logic of the two FIFOs apart.
            always_ff @(posedge src_clk) move <= !src_rst && src_valid && src_ready && !move;

            or25_record_fifo #(.ADDR_BITS(ADDR_BITS), .USE_SPRAM(1)) records (
                .clk(src_clk), .rst(src_rst),
                .wr_valid(rec_valid), .wr_data(rec_data), .wr_commit(rec_commit),
                .wr_header(rec_header), .wr_abort(rec_abort), .dropped(src_dropped),
                .rd_valid(src_valid), .rd_data(src_word), .rd_ready(move), .level(unused_level),
                .total(src_total)
            );
            // A new word needs less than 1 us through this one, so 4 places are enough
            or25_async_fifo #(.WIDTH(32), .ADDR_BITS(2)) crossing (
                .wr_clk(src_clk), .wr_rst(src_rst),
                .wr_valid(move), .wr_data(src_word), .wr_ready(src_ready),
                .rd_clk(clk), .rd_rst(rst),
                .rd_valid(dst_valid), .rd_data(dst_word), .rd_ready(taken)
            );
        end else begin : g_bram
            // The block RAM is the crossing. A word is read again in every cycle, and level
            // counts it only long after it was written.
            logic                 write, src_take;
            logic [ADDR_BITS-1:0] wr_addr;
            logic [31:0]          wr_word;
            logic [ADDR_BITS:0]   src_taken;  // words_out on src_clk
            (* ram_style = "block" *) logic [31:0] mem [0:2**ADDR_BITS-1];

            or25_record_writer #(.ADDR_BITS(ADDR_BITS)) writer (
                .clk(src_clk), .rst(src_rst),
                .wr_valid(rec_valid), .wr_data(rec_data), .wr_commit(rec_commit),
                .wr_header(rec_header), .wr_abort(rec_abort), .dropped(src_dropped),
                .rd_ptr(src_taken), .total(src_total), .write, .wr_addr, .wr_word
            );
            always_ff @(posedge src_clk) if (write) mem[wr_addr] <= wr_word;
            always_ff @(posedge clk) dst_word <= mem[words_out[ADDR_BITS-1:0]];
            always_comb dst_valid = level != '0;

            or25_sync_pulse sync_take (
                .src_clk(clk), .src_rst(rst), .src_pulse(take), .dst_clk(src_clk),
                .dst_rst(src_rst), .dst_pulse(src_take)
            );
            always_ff @(posedge src_clk) begin
                if (src_rst) src_taken <= '0;
                else if (src_take) src_taken <= src_taken + ONE;
            end
        end
    endgenerate

    // ---- Level ----
    // Both sides count all words since the reset, modulo twice the depth: the source those that
    // are complete, the host those that it has taken. src_total stays the same for at least 16
    // cycles after a commit, longer than the pulse needs, so it crosses without a register of
    // its own.
    logic               new_total, too_early;
    logic [ADDR_BITS:0] next_level;

    or25_sync_pulse sync_total (
        .src_clk, .src_rst, .src_pulse(rec_commit), .dst_clk(clk), .dst_rst(rst),
        .dst_pulse(new_total)
    );

    always_comb begin
        next_level = words_in - words_out - {{ADDR_BITS{1'b0}}, take};
        // A word can be taken before words_in counts it. The difference is then just below 0.
        too_early  = next_level[ADDR_BITS -: 2] == 2'b11;
    end

    always_ff @(posedge clk) begin
        if (rst) words_in <= '0;
        else if (new_total) words_in <= src_total;
        if (rst) words_out <= '0;
        else if (take) words_out <= words_out + ONE;
        if (rst || too_early) level <= '0;
        else level <= next_level;
    end
endmodule

`default_nettype wire
