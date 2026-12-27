// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only. Written from
// the public Lattice documentation. The start-up time is 1 us instead of the typical 100 us, to
// keep simulations short. A testbench may set period to try the limits of the oscillator. Needs
// a time unit of 1 ns, which sim/cocotb/or25_sim.py sets.
`default_nettype none

module SB_HFOSC #(
    parameter CLKHF_DIV = "0b00"
) (
    input  wire CLKHFPU,
    input  wire CLKHFEN,
    output wire CLKHF
);
    real  period = CLKHF_DIV == "0b00" ? 20.834 : CLKHF_DIV == "0b01" ? 41.666 :
                   CLKHF_DIV == "0b10" ? 83.334 : 166.666;
    logic running = 1'b0;
    logic osc = 1'b0;

`ifndef VERILATOR
    // CLKHFPU can be a constant 1, which gives no edge
    always begin
        running = 1'b0;
        wait (CLKHFPU);
        #1000;
        running = 1'b1;
        wait (!CLKHFPU);
    end
    always begin
        wait (running && CLKHFEN);
        osc = 1'b1;
        #(period / 2.0);
        osc = 1'b0;
        #(period / 2.0);
    end
`endif
    assign CLKHF = osc;
endmodule

`default_nettype wire
