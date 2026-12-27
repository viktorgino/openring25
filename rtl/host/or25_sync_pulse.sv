// SPDX-License-Identifier: Apache-2.0
// Brings single pulses to another clock, specs/gateware.md section 6.2.
// Each pulse flips a bit, and each change of that bit gives a pulse on the other side. No reset
// clears the bit, because the other side would take that for a pulse.
`default_nettype none

module or25_sync_pulse (
    input  wire  src_clk,
    input  wire  src_rst,
    input  wire  src_pulse,
    input  wire  dst_clk,
    input  wire  dst_rst,
    output logic dst_pulse
);
    logic flip, flip_dst, flip_seen;

    initial flip = 1'b0;
    always @(posedge src_clk) begin
        if (src_pulse && !src_rst) flip <= !flip;
    end

    or25_sync_bits sync (.clk(dst_clk), .d(flip), .q(flip_dst));

    initial flip_seen = 1'b0;
    always @(posedge dst_clk) flip_seen <= flip_dst;

    always_ff @(posedge dst_clk) dst_pulse <= !dst_rst && flip_dst != flip_seen;
endmodule

`default_nettype wire
