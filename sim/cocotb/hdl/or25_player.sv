// SPDX-License-Identifier: Apache-2.0
// Clocks a table of input values through a module and writes its outputs to a file. The channel
// tests need millions of cycles, which would take too long with a Python step in each of them.
// Python side and file format: Player in sim/cocotb/or25_channels.py. For simulation only.
//
// One word per cycle. The inputs change half a period before the clock edge that samples them,
// and a word of the trace holds the outputs just after that edge.
`default_nettype none

module or25_player #(
    parameter IN_BITS = 1,
    parameter OUT_BITS = 4
) (
    output logic                clk,
    output logic [IN_BITS-1:0]  drive,
    input  wire  [OUT_BITS-1:0] seen
);
    localparam MAX_CYCLES = 1 << 19;

    logic [8*512-1:0]    stimulus_path;
    logic [8*512-1:0]    trace_path;
    logic                go;
    logic                done;
    integer              length;
    integer              moved;  // first cycle after which an output moved without a clock edge, or -1

    // Memories, because reading and writing a file in each cycle takes longer
    logic [IN_BITS-1:0]  stimulus[0:MAX_CYCLES-1];
    logic [OUT_BITS-1:0] trace[0:MAX_CYCLES-1];
    integer              cycle;

    initial begin
        clk   = 1'b0;
        go    = 1'b0;
        done  = 1'b0;
        moved = -1;
    end

    always @(posedge go) begin
        done  = 1'b0;
        moved = -1;
        if (length > MAX_CYCLES) $fatal(1, "or25_player: the table is too long");
        $readmemh(stimulus_path, stimulus, 0, length - 1);
        for (cycle = 0; cycle < length; cycle = cycle + 1) begin
            clk   = 1'b0;
            drive = stimulus[cycle];
            #9;
            // The inputs have changed since the last edge, but registers have not
            if (cycle > 0 && moved < 0 && seen !== trace[cycle-1]) moved = cycle - 1;
            #1 clk = 1'b1;
            #1 trace[cycle] = seen;
            #9;
        end
        $writememh(trace_path, trace, 0, length - 1);
        done = 1'b1;
    end
endmodule

`default_nettype wire
