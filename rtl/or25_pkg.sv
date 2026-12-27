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

    // Frames for one slip count, specs/clocking_cdr.md section 5.3
    localparam logic [11:0] SLIP_FRAMES = 12'd1024;

    // Lint looks at one module at a time, and none of them uses all constants
    localparam logic unused = &{1'b0, PRE_NONE, PRE_BLOCK, PRE_FRAME, PRE_ALT,
                                DEF_PRE_BLOCK, DEF_PRE_FRAME, DEF_PRE_ALT, DEF_N_CDR, DEF_N_VIOL,
                                SLIP_FRAMES};
endpackage

`default_nettype wire
