// SPDX-License-Identifier: Apache-2.0
// Keeps a copy of a group of signals on another clock, specs/gateware.md section 6.2.
// The source takes a new sample only after the other side has taken the last one, so the word
// that crosses never changes while it is read. One round takes about 5 cycles of dst_clk and
// 3 of src_clk. No reset touches the exchange, so a reset of one side cannot upset it.
`default_nettype none

module or25_sync_snapshot #(
    parameter int WIDTH = 8
) (
    input  wire              src_clk,
    input  wire              src_rst,
    input  wire  [WIDTH-1:0] src_data,
    input  wire              dst_clk,
    input  wire              dst_rst,
    output logic [WIDTH-1:0] dst_data
);
    logic             sent, sent_dst;    // flips with each sample
    logic             taken, taken_src;  // follows when the sample was taken
    logic [WIDTH-1:0] hold;

    or25_sync_bits sync_taken (.clk(src_clk), .d(taken), .q(taken_src));

    initial sent = 1'b0;
    always @(posedge src_clk) begin
        if (taken_src == sent) sent <= !sent;
    end
    always_ff @(posedge src_clk) begin
        if (taken_src == sent) hold <= src_data;
    end

    or25_sync_bits sync_sent (.clk(dst_clk), .d(sent), .q(sent_dst));

    initial taken = 1'b0;
    always @(posedge dst_clk) taken <= sent_dst;

    // The first sample after a reset may be old, if one of the clocks had stopped
    logic fresh;
    always_ff @(posedge dst_clk) begin
        if (dst_rst) begin
            fresh    <= 1'b0;
            dst_data <= '0;
        end else if (sent_dst != taken) begin
            fresh <= 1'b1;
            if (fresh) dst_data <= hold;
        end
    end

    wire unused_src_rst = src_rst;
endmodule

`default_nettype wire
