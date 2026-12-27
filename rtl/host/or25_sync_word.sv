// SPDX-License-Identifier: Apache-2.0
// or25_sync_pulse with a word, specs/gateware.md section 6.2.
// The word is held for at least 4 cycles of the slower clock. The other side is told in the third
// cycle after the change of flip, when the word has been stable for more than one cycle.
`default_nettype none

module or25_sync_word #(
    parameter int WIDTH = 8
) (
    input  wire              src_clk,
    input  wire              src_rst,
    input  wire              src_valid,
    input  wire  [WIDTH-1:0] src_data,
    input  wire              dst_clk,
    input  wire              dst_rst,
    output logic             dst_valid,
    output wire  [WIDTH-1:0] dst_data
);
    logic             flip, flip_dst, flip_seen;
    logic [WIDTH-1:0] hold;

    initial flip = 1'b0;
    always @(posedge src_clk) begin
        if (src_valid && !src_rst) flip <= !flip;
    end
    always_ff @(posedge src_clk) begin
        if (src_valid && !src_rst) hold <= src_data;
    end

    or25_sync_bits sync (.clk(dst_clk), .d(flip), .q(flip_dst));

    initial flip_seen = 1'b0;
    always @(posedge dst_clk) flip_seen <= flip_dst;

    always_ff @(posedge dst_clk) dst_valid <= !dst_rst && flip_dst != flip_seen;
    assign dst_data = hold;  // it does not change again before dst_valid has passed
endmodule

`default_nettype wire
