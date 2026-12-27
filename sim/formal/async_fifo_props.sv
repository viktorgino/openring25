// SPDX-License-Identifier: Apache-2.0
// Proof that or25_async_fifo loses, repeats and changes no word, specs/gateware.md section 5.7.
// It uses only the ports.
//
// The FIFO does not look at its data, so the harness may choose what the words are, and one bit is
// enough: two neighbours that the solver picks are 1, and all others are 0. The words must then
// come out as zeros, 1, 1, zeros. A word that is lost, repeated, changed or in the wrong place
// breaks this for some choice of the two.
//
// The macros ORDER and SPACE choose one half of the properties, because each half alone is proved
// much faster than both together.
//
// The two clocks are free inputs, so every order of their edges is included. All signals here run
// on the time steps of the solver. What a clock edge sampled is the value of the step before it.
`default_nettype none

module async_fifo_props;
    localparam ADDR_BITS = 2;
    localparam DEPTH = 1 << ADDR_BITS;
    localparam OVERLAP = 2'd3;   // edges of each clock while both resets are on
    localparam MAX_WAIT = 4'd8;  // edges of the waiting side until it must see a change

    localparam NEITHER = 2'd0, FIRST = 2'd1, BOTH = 2'd2;  // how many of the two words have passed

    (* gclk *) logic step;
    (* anyseq *) logic wr_clk, rd_clk, wr_rst, rd_rst, wr_valid, rd_ready;
    (* anyseq *) logic wr_data;
    logic wr_ready, rd_valid;
    logic rd_data;

    or25_async_fifo #(.WIDTH(1), .ADDR_BITS(ADDR_BITS)) dut (.*);

    // ---- The step before ----
    logic started = 1'b0;
    logic wr_clk1, wr_rst1, wr_valid1, wr_ready1, wr_data1;
    logic rd_clk1, rd_rst1, rd_ready1, rd_valid1, rd_data1;

    always @(posedge step) begin
        started   <= 1'b1;
        {wr_clk1, wr_rst1, wr_valid1, wr_data1, wr_ready1} <= {wr_clk, wr_rst, wr_valid, wr_data, wr_ready};
        {rd_clk1, rd_rst1, rd_ready1, rd_data1, rd_valid1} <= {rd_clk, rd_rst, rd_ready, rd_data, rd_valid};
    end

    logic wr_edge, rd_edge, write, read;
    always_comb begin
        wr_edge = started && wr_clk && !wr_clk1;
        rd_edge = started && rd_clk && !rd_clk1;
        write   = wr_edge && !wr_rst1 && wr_valid1 && wr_ready1;
        read    = rd_edge && !rd_rst1 && rd_valid1 && rd_ready1;
    end

    // ---- Assumptions: inputs change with their clock, and resets overlap ----
    logic [1:0] both_wr = 2'd0, both_rd = 2'd0;  // edges seen with both resets on
    logic       reset_done, reset_rises;
    always_comb begin
        reset_done  = both_wr == OVERLAP && both_rd == OVERLAP;
        reset_rises = started && ((wr_rst && !wr_rst1) || (rd_rst && !rd_rst1));
    end

    always @(posedge step) begin
        if (reset_rises) begin
            both_wr <= 2'd0;
            both_rd <= 2'd0;
        end else if (wr_rst1 && rd_rst1 && started) begin
            if (wr_edge && both_wr != OVERLAP) both_wr <= both_wr + 2'd1;
            if (rd_edge && both_rd != OVERLAP) both_rd <= both_rd + 2'd1;
        end
    end

    always_comb begin
        if (!started) assume (wr_rst && rd_rst && !wr_clk && !rd_clk);
        if (started && !wr_edge) assume ({wr_rst, wr_valid, wr_data} == {wr_rst1, wr_valid1, wr_data1});
        if (started && !rd_edge) assume ({rd_rst, rd_ready} == {rd_rst1, rd_ready1});
        if (started && !reset_done) assume (!(wr_rst1 && !wr_rst) && !(rd_rst1 && !rd_rst));
    end

    // ---- The two words ----
    // From the start of a reset until both sides have seen it, nothing is checked
    logic [1:0] written = NEITHER, seen = NEITHER;
    logic       valid;
    always_comb valid = reset_done && !reset_rises;

    always_comb begin
        if (write && written == FIRST) assume (wr_data1);
        if (write && written == BOTH) assume (!wr_data1);
`ifndef SPACE
        if (valid && read) begin
            if (seen == NEITHER && written == NEITHER) not_before_it_was_written: assert (!rd_data1);
            if (seen == FIRST) neighbour_follows: assert (rd_data1 && written == BOTH);
            if (seen == BOTH) no_word_comes_twice: assert (!rd_data1);
        end
`endif
    end

    always @(posedge step) begin
        if (!valid) begin
            written <= NEITHER;
            seen    <= NEITHER;
        end else begin
            if (write && wr_data1) written <= written + 2'd1;
            if (read && rd_data1) seen <= seen + 2'd1;
        end
    end

    // ---- Resets and registered outputs ----
    always_comb begin
        if (wr_edge && wr_rst1) not_ready_in_reset: assert (!wr_ready);
        if (rd_edge && rd_rst1) not_valid_in_reset: assert (!rd_valid);
        // Outputs are registers of their own side
        if (started && !wr_edge && both_wr != 0) ready_is_registered: assert (wr_ready == wr_ready1);
        if (started && !rd_edge && both_rd != 0) valid_is_registered: assert (rd_valid == rd_valid1);
        if (rd_edge && valid && !rd_rst1 && rd_valid1 && !rd_ready1) begin
            valid_waits: assert (rd_valid);
`ifndef SPACE
            word_waits: assert (rd_data == rd_data1);
`endif
        end
    end

`ifndef ORDER
    // ---- Number of words, and time until the other side sees a word or a free place ----
    logic [ADDR_BITS+1:0] count = 0;
    logic [3:0] rd_wait = 4'd0, wr_wait = 4'd0;
    // The two sides need edges of both clocks until they start after a reset. The cocotb test
    // checks that time, and the waiting times here count from the first sign of life.
    logic       rd_awake = 1'b0, wr_awake = 1'b0;
    always @(posedge step) begin
        if (!valid) count <= 0;
        else count <= count + write - read;
        rd_awake <= valid && !rd_rst && !wr_rst && (rd_awake || rd_valid);
        wr_awake <= valid && !rd_rst && !wr_rst && (wr_awake || wr_ready);
        if (!valid || !rd_awake || count == 0 || rd_valid) rd_wait <= 4'd0;
        else if (rd_edge) rd_wait <= rd_wait + 4'd1;
        if (!valid || !wr_awake || count >= DEPTH || wr_ready) wr_wait <= 4'd0;
        else if (wr_edge) wr_wait <= wr_wait + 4'd1;
    end

    always_comb begin
        if (valid && read) no_word_from_nowhere: assert (count != 0);
        if (valid) memory_is_not_overrun: assert (count <= DEPTH + 2);  // 2 for output registers
        no_word_is_lost: assert (rd_wait < MAX_WAIT);
        no_place_is_lost: assert (wr_wait < MAX_WAIT);
    end

    // ---- The assumptions leave room for all of this ----
    logic [3:0] total = 4'd0;
    logic       was_full = 1'b0, second_reset = 1'b0;
    always @(posedge step) begin
        if (valid && write && total != 4'd15) total <= total + 4'd1;
        if (valid && count >= DEPTH && !wr_ready) was_full <= 1'b1;
        if (reset_rises && total != 0) begin
            second_reset <= 1'b1;
            total        <= 4'd0;
            was_full     <= 1'b0;
        end
    end

    always_comb begin
        full_then_empty: cover (was_full && valid && count == 0);
        wrap_around: cover (total > DEPTH + 1 && valid && seen == BOTH && written == BOTH);
        works_after_a_second_reset: cover (second_reset && valid && read && seen == FIRST);
        written_long_after_the_reset: cover (valid && count == 2 && wr_awake && !rd_awake);
        both_sides_at_once: cover (valid && write && read);
    end
`endif
endmodule

`default_nettype wire
