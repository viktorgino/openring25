// SPDX-License-Identifier: Apache-2.0
// or25_ring_monitor with or25_batch at its ports, for test_ring_monitor.py.
`default_nettype none

module or25_ring_monitor_batch (
    input wire        rst,
    input wire [13:0] cfg_n_stable
);
    wire       clk;
    wire       frame_end, lost, frame_bmc_ok, frame_parity_ok;
    wire [1:0] frame_pre;
    wire [3:0] frame_bd;
    wire       lock_stable, bd_valid, ring_closed;
    wire [3:0] bd;

    // Same order as MONITOR_INPUTS and MONITOR_OUTPUTS in or25_framing.py
    or25_batch #(
        .IN (10),
        .OUT(7)
    ) batch (
        .clk, .rst,
        .in({frame_end, lost, frame_pre, frame_bmc_ok, frame_parity_ok, frame_bd}),
        .out({lock_stable, bd_valid, bd, ring_closed})
    );

    or25_ring_monitor dut (
        .clk, .rst, .frame_end, .lost, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd,
        .cfg_n_stable, .lock_stable, .bd_valid, .bd, .ring_closed
    );
endmodule

`default_nettype wire
