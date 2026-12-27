// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only.

module SB_DFF (
    output logic Q,
    input wire C,
    input wire D
);
    initial Q = 1'b0;
    always @(posedge C) Q <= D;
endmodule
