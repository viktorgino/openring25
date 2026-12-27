// SPDX-License-Identifier: Apache-2.0
// Proof that or25_record_fifo loses, repeats and changes no word and keeps records whole,
// specs/gateware.md section 5.5. It uses only the ports.
//
// The FIFO does not look at its data, so the harness may choose what the words are, and one bit is
// enough. The solver picks two words that must come out one after the other: header and first body
// word, two body words, or the last word of a record and the header of the next one that is
// neither aborted nor dropped. These two are 1, and all other words are 0. The words must then
// come out as zeros, 1, 1, zeros. A word that is lost, repeated, changed or in the wrong place
// breaks this for some choice of the two, and so does a record that is split or incomplete.
//
// A macro chooses the task:
//   ORDER  Order and completeness of the records with 4 places, for all times and all inputs that
//          the contract allows. With 8 places this proof takes too long. A FIFO with 4 places may
//          drop every record by contract, so this task alone does not show enough.
//   STEPS  All properties with 8 places, for a limited number of steps after one reset. To get
//          further in the same time, write events come on a grid of 8 cycles, rd_ready changes only
//          there, and the first 4 events are words of a body.
//   COVER  Shows that the assumptions are not empty, also with 8 places.
`default_nettype none

module record_fifo_props (
    input wire clk
);
`ifdef ORDER
    localparam ADDR_BITS = 2;
`else
    localparam ADDR_BITS = 3;
`endif
    localparam DEPTH = 1 << ADDR_BITS;
    localparam GAP = 4'd8;  // least distance of two write events

    (* anyseq *) logic rst, wr_valid, wr_commit, wr_abort, rd_ready;
    (* anyseq *) logic second;  // choice of the solver between two kinds of neighbours
    (* anyseq *) logic [31:0] wr_data, wr_header;
    logic dropped, rd_valid;
    logic [31:0] rd_data;
    logic [ADDR_BITS:0] level, total;

    or25_record_fifo #(.ADDR_BITS(ADDR_BITS), .USE_SPRAM(0)) dut (.*);

    // ---- Assumptions ----
    logic       started = 1'b0;
    logic [3:0] quiet = GAP;  // cycles since the last write event
    logic       event_now;
    always_comb event_now = wr_valid || wr_commit || wr_abort;
`ifdef STEPS
    logic [2:0] phase = 3'd0;
    logic       ready_before;
    logic [2:0] words = 3'd0;
    always @(posedge clk) begin
        phase        <= phase + 3'd1;
        ready_before <= rd_ready;
        if (started && wr_valid && words != 3'd4) words <= words + 3'd1;
    end
`endif
`ifdef COVER
    logic [4:0] number = 5'd0;    // of write events so far
    (* anyconst *) logic [1:0] pair;  // where the two words are, see below
    always @(posedge clk) if (event_now && number != 5'd31) number <= number + 5'd1;
`endif

    always @(posedge clk) begin
        started <= 1'b1;
        if (event_now) quiet <= 4'd1;
        else if (quiet != GAP) quiet <= quiet + 4'd1;
    end

    always_comb begin
        if (!started) assume (rst);
        if (rst) assume (!event_now);
        assume (wr_valid + wr_commit + wr_abort <= 1);
        if (quiet != GAP) assume (!event_now);
`ifdef STEPS
        if (started) begin
            assume (!rst);
            assume (phase == 3'd0 || (!event_now && rd_ready == ready_before));
            if (words != 3'd4) assume (event_now == wr_valid && (phase != 3'd0 || wr_valid));
        end
`endif
`ifdef COVER
        // One fixed sequence of write events, because a search for the cases takes too long:
        //   0 to 3    a record that fills the usable places, while nothing is read
        //   4 to 13   one that is too long
        //   14 to 16  one that is kept
        //   17 to 19  one that is aborted
        //   20 to 22  one that is kept, then headers without a body
        // The two words are a header and its first word (pair 0), the last word of a record and
        // the next header that is not dropped (pair 1), or two body words (other values).
        if (started) begin
            assume (!rst && event_now == (quiet == GAP));
            assume (rd_ready == (number > 5'd4));
            if (event_now) begin
                assume (wr_abort == (number == 5'd19));
                assume (wr_commit == (number == 5'd3 || number == 5'd13 || number == 5'd16 || number >= 5'd22));
            end
        end
        assume (second == (pair == 2'd0));
        assume (wr_header == wr_data && wr_data[31:1] == 0);
        case (pair)
            2'd0:    assume (wr_data[0] == (number == 5'd0 || number == 5'd3));
            2'd1:    assume (wr_data[0] == (number == 5'd2 || number == 5'd13 || number == 5'd16));
            default: assume (wr_data[0] == (number == 5'd20 || number == 5'd21));
        endcase
`endif
    end

    // ---- The two words on the write side ----
    localparam NONE = 3'd0;     // not chosen yet
    localparam SECOND = 3'd1;   // the second one starts the current body, and its header is the first
    localparam FIRST = 3'd2;    // the first one is the last word so far, in the current record
    localparam WITHIN = 3'd3;   // both are in the current record
    localparam NEXT = 3'd4;     // the first one ends a complete record, the next header is the second
    localparam DONE = 3'd5;     // both are in complete records

    // An abort or a drop goes back to the state at the start of the record
    logic [2:0] state = NONE, at_start = NONE, at_last_start = NONE;
    logic [2:0] now, start_now, after;
    logic       empty = 1'b1;       // the current record has no body yet
    logic       undecided = 1'b0;   // the last complete record can still be dropped
    logic       word;
    always_comb begin
        now       = dropped ? at_last_start : state;
        start_now = dropped ? at_last_start : at_start;
        word      = wr_valid ? wr_data[0] : wr_header[0];
        after     = now;
        if (wr_valid) begin
            case (now)
                NONE: if (word) after = empty && second ? SECOND : FIRST;
                FIRST: begin
                    assume (word);
                    after = WITHIN;
                end
                default: assume (!word);
            endcase
        end else if (wr_commit) begin
            case (now)
                NONE: begin
                    if (!empty) assume (!word);
                    if (word) after = NEXT;
                end
                FIRST: begin
                    assume (!word);
                    after = NEXT;
                end
                SECOND, NEXT: begin
                    assume (word);
                    after = DONE;
                end
                default: begin
                    assume (!word);
                    after = DONE;
                end
            endcase
        end else if (wr_abort) begin
            after = start_now;
        end
    end

    always @(posedge clk) begin
        state    <= after;
        at_start <= wr_commit ? after : start_now;
        if (wr_commit) at_last_start <= start_now;
        if (wr_commit) undecided <= 1'b1;
        else if (dropped || quiet >= GAP - 1) undecided <= 1'b0;
        if (event_now) empty <= !wr_valid;
        if (rst) begin
            {state, at_start} <= {NONE, NONE};
            {empty, undecided} <= 2'b10;
        end
    end

    // ---- The two words on the read side ----
    logic       take;
    logic [1:0] seen = 2'd0;  // how many of them have come out
    always_comb take = rd_valid && rd_ready && !rst;
    always @(posedge clk) begin
        if (rst) seen <= 2'd0;
        else if (take && rd_data[0]) seen <= seen + 2'd1;
    end

    logic waits = 1'b0, word_before;
    always @(posedge clk) begin
        waits       <= rd_valid && !rd_ready && !rst;
        word_before <= rd_data[0];
    end

    always_comb begin
        if (started && take) begin
            // at_start tells which of them are in complete records
            if (seen == 2'd0 && at_start == NONE) not_before_its_wr_commit: assert (!rd_data[0]);
            if (seen == 2'd1) neighbour_follows: assert (rd_data[0] && at_start == DONE);
            if (seen == 2'd2) no_word_comes_twice: assert (!rd_data[0]);
        end
        if (started && dropped && !rst) begin
            one_pulse_per_commit: assert (undecided);
            dropped_as_a_whole: assert (!(at_last_start == NONE && seen != 2'd0) &&
                                        !(at_last_start == NEXT && seen == 2'd2));
        end
        if (started && waits) word_waits: assert (rd_valid && rd_data[0] == word_before);
    end

`ifndef ORDER
    // ---- Number of words, and which records may be dropped ----
    // Only those of which some word found less than 4 free places. A place may be free again
    // 8 cycles after its word was taken.
    logic [ADDR_BITS+2:0] count = 0;                // words of complete records
    logic [ADDR_BITS+1:0] body = 0, last = 0;       // of the current record, places of the last one
    logic [ADDR_BITS+2:0] left;
    logic [7:0] taken = 8'd0;
    logic [3:0] recent;
    logic       tight = 1'b0, last_tight = 1'b0, tight_now;
    logic [4:0] unread = 5'd0;  // cycles with a complete record and without rd_valid

    always_comb begin
        left   = count - take - (dropped ? last : 0);
        recent = taken[0] + taken[1] + taken[2] + taken[3] + taken[4] + taken[5] + taken[6] + taken[7];
        // The header has its place from the first word on
        tight_now = count + recent + body + (wr_valid ? 2 : 1) > DEPTH - 4;
    end

    always @(posedge clk) begin
        count <= wr_commit ? left + body + 1'b1 : left;
        if (wr_commit) last <= body + 1'b1;
        if (wr_commit || wr_abort) body <= 0;
        else if (wr_valid && body != 2 * DEPTH) body <= body + 1'b1;
        taken <= {taken[6:0], take};
        if (wr_valid) tight <= tight || tight_now;
        if (wr_commit) last_tight <= tight || tight_now;
        if (wr_commit || wr_abort) tight <= 1'b0;
        if (rd_valid || count == 0) unread <= 5'd0;
        else if (unread != 5'd31) unread <= unread + 5'd1;
        if (rst) begin
            {count, body, tight, taken, unread} <= 0;
        end
    end

    always_comb begin
        if (started && take) no_word_from_nowhere: assert (count != 0);
        if (started && dropped && !rst) dropped_only_if_full: assert (last_tight);
        if (started && !rst && !undecided) level_is_possible: assert (level <= count + recent);
        no_word_is_lost: assert (unread <= 5'd16);
    end

`endif

`ifdef COVER
    // ---- The assumptions leave room for all of this ----
    logic       drop_seen = 1'b0, abort_seen = 1'b0, both;
    logic [3:0] words_out = 4'd0;
    always @(posedge clk) begin
        if (started && dropped) drop_seen <= 1'b1;
        if (wr_abort && body > 1) abort_seen <= 1'b1;
        if (take && words_out != 4'd15) words_out <= words_out + 4'd1;
    end
    always_comb begin
        both = started && take && rd_data[0] && seen == 2'd1 && at_start == DONE;
        all_usable_places: cover (started && !undecided && count == DEPTH - 4);
        header_and_first_word: cover (both && pair == 2'd0);
        neighbours_across_a_drop: cover (both && pair == 2'd1 && drop_seen);
        kept_after_an_abort: cover (both && pair == 2'd2 && abort_seen);
        wrap_around: cover (both && words_out > DEPTH);
    end
`endif
endmodule

`default_nettype wire
