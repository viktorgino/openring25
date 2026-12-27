// SPDX-License-Identifier: Apache-2.0
// Two registers for each bit that comes from another clock, specs/gateware.md section 6.2.
// Each d must come straight from a register or a pin, or a short wrong value could be caught.
`default_nettype none

module or25_sync_bits #(
    parameter int WIDTH = 1
) (
    input  wire              clk,
    input  wire  [WIDTH-1:0] d,
    output logic [WIDTH-1:0] q
);
    logic [WIDTH-1:0] first;

    initial begin
        first = '0;
        q     = '0;
    end
    always @(posedge clk) begin  // always_ff allows no initial value
        first <= d;
        q     <= first;
    end
endmodule

`default_nettype wire
