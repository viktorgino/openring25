// SPDX-License-Identifier: Apache-2.0
// Makes the clock, plays the inputs of 64 cycles and records the outputs. Python acts only once
// in 64 cycles, which makes long tests several times faster. Python side: BatchBench in
// or25_tb.py.
`default_nettype none

module or25_batch #(
    parameter int IN  = 1,
    parameter int OUT = 1
) (
    output logic          clk,
    input  wire           rst,
    output wire [ IN-1:0] in,
    input  wire [OUT-1:0] out
);
    // The first cycle is in the lowest bits. Python writes play and reads record.
    logic [64*IN-1:0]  play;
    logic [64*OUT-1:0] record;
    logic [5:0]        n;

    initial clk = 1'b0;
    always #10 clk = !clk;  // CLK_NS in or25_tb.py

    // Inputs change and outputs are read at the falling edge, as in or25_tb.py
    assign in = play[n*IN+:IN];
    always @(negedge clk) begin
        if (rst) begin
            n <= 6'd0;
        end else begin
            record[n*OUT+:OUT] <= out;
            n <= n + 6'd1;
        end
    end
endmodule

`default_nettype wire
