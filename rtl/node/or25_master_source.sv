// SPDX-License-Identifier: Apache-2.0
// Content of the frames of a TimingMaster, specs/gateware.md section 8.2.
`default_nettype none

module or25_master_source (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    input  wire  [9:0] ui_cnt,
    input  wire        ui_start,
    input  wire  [3:0] run_bd,
    input  wire        run_pattern,
    input  wire        lock_stable,
    input  wire        byte_req,
    input  wire  [5:0] byte_idx,
    output logic [5:0] rd_idx,
    input  wire  [7:0] rd_data,
    input  wire  [7:0] ins_mask,
    input  wire  [7:0] ins_data,
    output logic [1:0] pre_type,
    output logic [3:0] bd,
    output logic [6:0] status,
    output logic [7:0] byte_data
);
    localparam logic [3:0] BD_OPEN = 4'd4;  // the ring is not closed

    // ---- Preamble and boundary descriptor ----
    logic [3:0] frame_no;     // of the frame that begins with the next ui_cnt = 0
    logic       first_frame;  // frame_no is 0
    logic       started;      // ui_cnt was 0, so pre_type has been used

    always_ff @(posedge clk) begin
        started <= en && ui_start;
        if (rst || !en) begin
            frame_no    <= 4'd0;
            first_frame <= 1'b1;
        end else if (started) begin
            frame_no    <= frame_no + 4'd1;
            first_frame <= frame_no == 4'd15;
        end
        if (rst || !lock_stable || run_bd < 4'd6) bd <= BD_OPEN;
        else bd <= run_bd;
    end

    always_comb begin
        pre_type = first_frame ? or25_pkg::PRE_BLOCK : or25_pkg::PRE_FRAME;
        status   = 7'd0;
    end

    // ---- Payload ----
    // The frame buffer needs one cycle more than there is after a request. Byte b is asked for
    // while ui_cnt is 16 b - 16 to 16 b - 1, so its number is known without the request.
    logic        next_payload;
    logic        payload;  // the last request was for one of the bytes 1 to 60
    logic [14:0] pattern;  // the last bits of the test pattern, the newest in bit 0
    logic  [7:0] source;

    always_comb next_payload = byte_req && byte_idx <= 6'd60;

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_idx  <= 6'd0;
            payload <= 1'b0;
        end else begin
            rd_idx  <= ui_cnt[9:4] + (ui_cnt[3:0] == 4'd15 ? 6'd2 : 6'd1);
            payload <= next_payload;
        end
        // Each bit is the XOR of those 14 and 15 bits before it, so 8 at a time need no longer chain
        if (rst || !en) pattern <= '1;
        else if (next_payload) pattern <= {pattern[6:0], pattern[13:6] ^ pattern[14:7]};
    end

    // Not registered: ins_mask and ins_data arrive just in time
    always_comb source = run_pattern ? pattern[7:0] : rd_data;
    always_comb byte_data = ((source & ~ins_mask) | (ins_data & ins_mask)) & {8{payload}};
endmodule

`default_nettype wire
