// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only. Written from
// the public Lattice documentation: 16K x 16, one port, a write enable for each 4 bits, and a
// registered output that holds its value while the memory is not selected. A write leaves the
// output unknown, because the documentation gives no value for it. Stops the simulation if one
// of the power saving modes is used.

module SB_SPRAM256KA (
    input wire [13:0] ADDRESS,
    input wire [15:0] DATAIN,
    input wire [3:0] MASKWREN,
    input wire WREN,
    input wire CHIPSELECT,
    input wire CLOCK,
    input wire STANDBY,
    input wire SLEEP,
    input wire POWEROFF,  // active low
    output logic [15:0] DATAOUT
);
    logic [15:0] mem[0:16383];

    always @(posedge CLOCK) begin
        if (CHIPSELECT && WREN) begin
            if (MASKWREN[0]) mem[ADDRESS][3:0] <= DATAIN[3:0];
            if (MASKWREN[1]) mem[ADDRESS][7:4] <= DATAIN[7:4];
            if (MASKWREN[2]) mem[ADDRESS][11:8] <= DATAIN[11:8];
            if (MASKWREN[3]) mem[ADDRESS][15:12] <= DATAIN[15:12];
            DATAOUT <= 16'hx;
        end else if (CHIPSELECT) begin
            DATAOUT <= mem[ADDRESS];
        end
        if (STANDBY !== 1'b0 || SLEEP !== 1'b0 || POWEROFF !== 1'b1)
            $fatal(1, "SB_SPRAM256KA: power saving is not modelled");
    end
endmodule
