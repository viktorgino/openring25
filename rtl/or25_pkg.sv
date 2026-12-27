// SPDX-License-Identifier: Apache-2.0
// Constants shared by the OpenRing25 gateware, specs/gateware.md section 1.
`default_nettype none

package or25_pkg;
    // Preamble types
    localparam logic [1:0] PRE_NONE  = 2'd0;
    localparam logic [1:0] PRE_BLOCK = 2'd1;
    localparam logic [1:0] PRE_FRAME = 2'd2;
    localparam logic [1:0] PRE_ALT   = 2'd3;

    // Default settings, specs/phy_layer.md section 5: the 8 UIs after a 0, first UI in bit 7
    localparam logic [7:0] DEF_PRE_BLOCK = 8'hE8;
    localparam logic [7:0] DEF_PRE_FRAME = 8'hE2;
    localparam logic [7:0] DEF_PRE_ALT   = 8'hE4;  // ASSUMED

    // Default settings, specs/clocking_cdr.md section 3.1
    localparam logic [4:0] DEF_N_CDR  = 5'd8;
    localparam logic [4:0] DEF_N_VIOL = 5'd16;
endpackage

`default_nettype wire
