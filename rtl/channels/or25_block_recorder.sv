// SPDX-License-Identifier: Apache-2.0
// Records of control blocks, specs/gateware.md section 5.6.
`default_nettype none

module or25_block_recorder (
    input  wire         clk,
    input  wire         rst,
    input  wire         run_en,
    input  wire         wr_valid,
    input  wire  [4:0]  wr_idx,
    input  wire  [7:0]  wr_data,
    input  wire         blk_valid,
    input  wire  [15:0] blk_err_mask,
    input  wire         blk_crc_ok,
    output logic        rec_valid,
    output logic [31:0] rec_data,
    output logic        rec_commit,
    output logic [31:0] rec_header,
    output logic        rec_abort
);
    // ---- Memory for two blocks ----
    logic       fill;  // half for the block that is coming in
    logic [7:0] rd_q;
    logic       busy;
    logic [6:0] step;  // 8 for each word: word, byte, and two cycles per byte
    (* ram_style = "block" *) logic [7:0] mem [0:63];

    always_ff @(posedge clk) begin
        if (wr_valid) mem[{fill, wr_idx}] <= wr_data;
        rd_q <= mem[{!fill, step[5:1]}];
    end

    // ---- Record ----
    logic [9:0]  sequence_no;  // starts below 0, because blk_valid counts before the use
    logic [15:0] err_mask;
    logic        crc_ok;
    logic [31:0] word;         // body words, first byte on top, and the header at last

    always_comb begin
        rec_data   = word;
        rec_header = word;
        rec_abort  = 1'b0;     // nothing is written before the block is complete
    end

    always_ff @(posedge clk) begin
        if (blk_valid) begin
            err_mask <= blk_err_mask;
            crc_ok   <= blk_crc_ok;
        end
        if (rst) begin
            fill        <= 1'b0;
            busy        <= 1'b0;
            step        <= 7'd0;
            sequence_no <= 10'h3FF;
            word        <= 32'd0;
            rec_valid   <= 1'b0;
            rec_commit  <= 1'b0;
        end else begin
            rec_valid  <= busy && !step[6] && step[2:0] == 3'd7;
            rec_commit <= busy && step[6] && step[2:0] == 3'd7;
            if (blk_valid) begin
                fill        <= !fill;
                sequence_no <= sequence_no + 10'd1;
                busy        <= run_en;
                step        <= 7'd0;
            end else if (busy) begin
                step <= step + 7'd1;
                if (step[6] && step[2:0] == 3'd7) busy <= 1'b0;
            end
            if (step[6]) word <= {5'd8, crc_ok, sequence_no, err_mask};
            else if (step[0]) word <= {word[23:0], rd_q};
        end
    end
endmodule

`default_nettype wire
