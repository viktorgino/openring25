// SPDX-License-Identifier: Apache-2.0
// Small FIFO between two clocks, specs/gateware.md section 5.7.
//
// Reset: a side that is reset stops, asks the other side to stop, and clears its pointer only
// when the other side has answered. So neither side ever sees a pointer jump while it works,
// even if only one reset is used or both end at different times. Both clocks must run for this.
`default_nettype none

module or25_async_fifo #(
    parameter int WIDTH = 8,
    parameter int ADDR_BITS = 4  // at least 2
) (
    input  wire              wr_clk,
    input  wire              wr_rst,
    input  wire              wr_valid,
    input  wire  [WIDTH-1:0] wr_data,
    output logic             wr_ready,
    input  wire              rd_clk,
    input  wire              rd_rst,
    output logic             rd_valid,
    output logic [WIDTH-1:0] rd_data,
    input  wire              rd_ready
);
    localparam logic [ADDR_BITS:0] ONE = 1;
    // Gray code of a pointer that is a whole FIFO ahead: the two top bits differ
    localparam logic [ADDR_BITS:0] FULL = (ONE << ADDR_BITS) | (ONE << (ADDR_BITS - 1));

    (* ram_style = "block" *) logic [WIDTH-1:0] mem [0:2**ADDR_BITS-1];

    // The pointers have one bit more than an address, to tell full from empty. The address is
    // taken from the Gray code: the memory does not mind the order. "ahead" is the binary value
    // of the pointer plus 1, and "step" its Gray code, so that both possible values for the next
    // cycle are there early.
    logic [ADDR_BITS:0] wr_gray, rd_gray;
    logic               wr_ask, rd_ask;        // asks the other side to stop
    logic               wr_answer, rd_answer;  // this side has stopped and its pointer is 0,
                                               // and it stays so during its own reset

    // ---- Write side ----
    logic [ADDR_BITS:0] wr_ahead, wr_step, wr_full;
    logic [ADDR_BITS:0] rd_gray_s1, rd_gray_s2;
    logic               rd_ask_s1, rd_ask_s2, rd_answer_s1, rd_answer_s2, rd_answer_s3;
    logic               wr_waits, wr_stop, wr_store, wr_clear;

    always_comb begin
        wr_store = wr_valid && wr_ready;
        wr_step  = wr_ahead ^ (wr_ahead >> 1);
        wr_full  = rd_gray_s2 ^ FULL;
        wr_stop  = wr_rst || wr_waits || wr_ask || rd_ask_s2 || rd_answer_s2;
        wr_clear = rd_ask_s2 || (wr_ask && rd_answer_s2);
    end

    // The flags start as 0 without a reset, or the two sides would wait for each other's X
    initial begin
        wr_ask       = 1'b0;
        wr_waits     = 1'b0;
        rd_ask_s1    = 1'b0;
        rd_ask_s2    = 1'b0;
        wr_answer    = 1'b0;
        rd_answer_s1 = 1'b0;
        rd_answer_s2 = 1'b0;
        rd_answer_s3 = 1'b0;
    end
    always @(posedge wr_clk) begin
        {rd_ask_s2, rd_ask_s1} <= {rd_ask_s1, rd_ask};
        wr_answer <= rd_ask_s2 || (wr_answer && wr_rst);
        {rd_answer_s3, rd_answer_s2, rd_answer_s1} <= {rd_answer_s2, rd_answer_s1, rd_answer};
        // An answer to the last question must be gone before the next question
        if (wr_ask) wr_ask <= wr_rst || !rd_answer_s3;
        else wr_ask <= (wr_rst || wr_waits) && !rd_answer_s2;
        wr_waits <= !wr_ask && (wr_rst || wr_waits) && rd_answer_s2;
    end

    always_ff @(posedge wr_clk) begin
        if (wr_store)
            mem[{wr_gray[ADDR_BITS] ^ wr_gray[ADDR_BITS-1], wr_gray[ADDR_BITS-2:0]}] <= wr_data;
        {rd_gray_s2, rd_gray_s1} <= {rd_gray_s1, rd_gray};
        if (wr_clear) begin
            wr_ahead <= ONE;
            wr_gray  <= '0;
        end else if (wr_store) begin
            wr_ahead <= wr_ahead + ONE;
            wr_gray  <= wr_step;
        end
        wr_ready <= !wr_stop && (wr_store ? wr_step != wr_full : wr_gray != wr_full);
    end

    // ---- Read side ----
    logic [ADDR_BITS:0] rd_ahead, rd_step, rd_next;
    logic [ADDR_BITS:0] wr_gray_s1, wr_gray_s2;
    logic               wr_ask_s1, wr_ask_s2, wr_answer_s1, wr_answer_s2, wr_answer_s3;
    logic               rd_waits, rd_stop, rd_take, rd_clear;
    logic [WIDTH-1:0]   rd_q;

    always_comb begin
        rd_take  = rd_valid && rd_ready;
        rd_step  = rd_ahead ^ (rd_ahead >> 1);
        rd_next  = rd_take ? rd_step : rd_gray;
        rd_stop  = rd_rst || rd_waits || rd_ask || wr_ask_s2 || wr_answer_s2;
        rd_clear = wr_ask_s2 || (rd_ask && wr_answer_s2);
        rd_data  = rd_q & {WIDTH{rd_valid}};
    end

    initial begin
        rd_ask       = 1'b0;
        rd_waits     = 1'b0;
        wr_ask_s1    = 1'b0;
        wr_ask_s2    = 1'b0;
        rd_answer    = 1'b0;
        wr_answer_s1 = 1'b0;
        wr_answer_s2 = 1'b0;
        wr_answer_s3 = 1'b0;
    end
    always @(posedge rd_clk) begin
        {wr_ask_s2, wr_ask_s1} <= {wr_ask_s1, wr_ask};
        rd_answer <= wr_ask_s2 || (rd_answer && rd_rst);
        {wr_answer_s3, wr_answer_s2, wr_answer_s1} <= {wr_answer_s2, wr_answer_s1, wr_answer};
        if (rd_ask) rd_ask <= rd_rst || !wr_answer_s3;
        else rd_ask <= (rd_rst || rd_waits) && !wr_answer_s2;
        rd_waits <= !rd_ask && (rd_rst || rd_waits) && wr_answer_s2;
    end

    always_ff @(posedge rd_clk) begin
        rd_q <= mem[{rd_next[ADDR_BITS] ^ rd_next[ADDR_BITS-1], rd_next[ADDR_BITS-2:0]}];
        {wr_gray_s2, wr_gray_s1} <= {wr_gray_s1, wr_gray};
        if (rd_clear) begin
            rd_ahead <= ONE;
            rd_gray  <= '0;
        end else if (rd_take) begin
            rd_ahead <= rd_ahead + ONE;
            rd_gray  <= rd_step;
        end
        rd_valid <= !rd_stop && (rd_take ? rd_step != wr_gray_s2 : rd_gray != wr_gray_s2);
    end
endmodule

`default_nettype wire
