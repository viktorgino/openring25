// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only: open-drain
// pin with a plain output (PIN_TYPE 0110_01).

module SB_IO_OD #(
    parameter logic [5:0] PIN_TYPE = 6'b000000
) (
    inout wire PACKAGEPIN,
    input wire LATCHINPUTVALUE,
    input wire CLOCKENABLE,
    input wire INPUTCLK,
    input wire OUTPUTCLK,
    input wire OUTPUTENABLE,
    input wire DOUT0,
    input wire DOUT1,
    output wire DIN0,
    output wire DIN1
);
    assign PACKAGEPIN = DOUT0 ? 1'bz : 1'b0;
    assign DIN0 = PACKAGEPIN;
    assign DIN1 = 1'b0;

    initial if (PIN_TYPE != 6'b011001) $fatal(1, "SB_IO_OD: PIN_TYPE %b is not modelled", PIN_TYPE);

    wire unused = &{1'b0, LATCHINPUTVALUE, CLOCKENABLE, INPUTCLK, OUTPUTCLK, OUTPUTENABLE, DOUT1};
endmodule
