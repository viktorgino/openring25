// SPDX-License-Identifier: Apache-2.0
// Decides whether the lock is stable and the ring closed, specs/gateware.md section 4.2.
`default_nettype none

module or25_ring_monitor (
    input  wire         clk,
    input  wire         rst,
    input  wire         frame_end,
    input  wire         lost,
    input  wire  [1:0]  frame_pre,
    input  wire         frame_bmc_ok,
    input  wire         frame_parity_ok,
    input  wire  [3:0]  frame_bd,
    input  wire  [13:0] cfg_n_stable,
    output logic        lock_stable,
    output logic        bd_valid,
    output logic [3:0]  bd,
    output logic        ring_closed
);
    logic [13:0] frame_no;  // number of the next frame since the last loss, starts at 1
    logic        stable_next, good;

    always_comb begin
        stable_next = lock_stable || frame_no == cfg_n_stable;
        good        = frame_pre != or25_pkg::PRE_NONE && frame_bmc_ok && frame_parity_ok;
    end

    // A frame in the same cycle comes before the loss, which then clears it too
    always_ff @(posedge clk) begin
        if (rst || lost) begin
            frame_no    <= 14'd1;
            lock_stable <= 1'b0;
            bd_valid    <= 1'b0;
            bd          <= 4'd0;
            ring_closed <= 1'b0;
        end else if (frame_end) begin
            frame_no    <= frame_no + 14'd1;  // no longer used once the lock is stable
            lock_stable <= stable_next;
            if (good) begin
                bd_valid    <= 1'b1;
                bd          <= frame_bd;
                ring_closed <= stable_next && frame_bd >= 4'd6;  // lowest valid value
            end
        end
    end
endmodule

`default_nettype wire
