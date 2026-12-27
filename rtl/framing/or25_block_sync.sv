// SPDX-License-Identifier: Apache-2.0
// Collects 16 frames into a control block, specs/gateware.md section 4.3.
// The decision about a frame falls when it ends. A sequence of 32 cycles then writes its two
// bytes and passes them through the CRC, one bit per cycle. Frames are far enough apart for that.
`default_nettype none

module or25_block_sync (
    input  wire         clk,
    input  wire         rst,
    input  wire         byte_valid,
    input  wire  [5:0]  byte_idx,
    input  wire  [7:0]  byte_data,
    input  wire         frame_end,
    input  wire         lost,
    input  wire  [1:0]  frame_pre,
    input  wire         frame_bmc_ok,
    input  wire         frame_parity_ok,
    input  wire  [3:0]  cfg_k_miss,
    input  wire  [15:0] cfg_crc_poly,
    input  wire  [15:0] cfg_crc_init,
    input  wire  [15:0] cfg_crc_xorout,
    input  wire         cfg_crc_refin,
    input  wire         cfg_crc_refout,
    input  wire  [4:0]  cfg_crc_first,
    input  wire  [4:0]  cfg_crc_last,
    output logic        block_locked,
    output logic [3:0]  frame_index,
    output logic        wr_valid,
    output logic [4:0]  wr_idx,
    output logic [7:0]  wr_data,
    output logic        blk_valid,
    output logic [15:0] blk_err_mask,
    output logic        blk_crc_ok,
    output logic        align_err,
    output logic        block_err,
    output logic        start_miss
);
    // ---- Decision ----
    // syncing and block_locked are never both set. With none of them, frame_index is 0.
    logic       syncing;
    logic       due;           // a block has to start with this frame
    logic       is_block, is_none, is_start;
    logic [3:0] misses_left;   // block starts without a known preamble until the lock is lost
    logic       restart;       // a block starts where none was due
    logic       give_up;       // no block starts where one was due
    logic       first_block;   // the block before this frame is complete and confirmed
    logic       busy;          // the sequence below is running
    logic       loss_pending;

    always_comb begin
        due         = frame_index == 4'd15;
        is_block    = frame_pre == or25_pkg::PRE_BLOCK;
        is_none     = frame_pre == or25_pkg::PRE_NONE;
        is_start    = is_block || frame_pre == or25_pkg::PRE_ALT;
        restart     = is_block && !due;
        give_up     = due && !is_start && !(block_locked && is_none && misses_left != 4'd1);
        first_block = syncing && due && is_start;
    end

    always_ff @(posedge clk) begin
        // A loss waits until the results of the frame before it are out
        loss_pending <= !rst && (lost || loss_pending) && (frame_end || busy);
        if (rst || ((lost || loss_pending) && !frame_end && !busy)) begin
            syncing      <= 1'b0;
            block_locked <= 1'b0;
            frame_index  <= 4'd0;
        end else if (frame_end) begin
            syncing      <= restart || (syncing && !due);
            block_locked <= first_block || (block_locked && !restart && !give_up);
            if (restart || give_up || !(syncing || block_locked)) frame_index <= 4'd0;
            else frame_index <= frame_index + 4'd1;
        end
        if (!block_locked) misses_left <= cfg_k_miss;
        else if (frame_end && due) misses_left <= is_none ? misses_left - 4'd1 : cfg_k_miss;

        align_err  <= !rst && frame_end && syncing && (restart || give_up);
        block_err  <= !rst && frame_end && block_locked && (restart || give_up);
        start_miss <= !rst && frame_end && block_locked && due && is_none;
    end

    // ---- Sequence after each frame ----
    // Steps 0 to 15 are for one control byte and 16 to 31 for the other one: write it, then
    // shift it through the CRC in the second half of the steps. A frame that belongs to no block
    // goes through this too, which does no harm.
    logic [4:0] step;
    logic       frame_err;
    logic       crc_frame;    // this frame carries the CRC. Valid from step 1 on.
    logic       swapped;      // its second byte comes first. Valid from step 2 on.
    logic       swap;
    logic [7:0] other_byte;   // wr_data holds the byte in progress
    logic       half;         // block byte wr_idx[0]. Valid from step 3 or 17 on.

    always_comb wr_idx = {frame_index, half};

    always_ff @(posedge clk) begin
        if (rst) begin
            busy         <= 1'b0;
            step         <= 5'd0;
            crc_frame    <= 1'b0;
            swapped      <= 1'b0;
            swap         <= 1'b0;
            half         <= 1'b0;
            wr_valid     <= 1'b0;
            wr_data      <= 8'd0;
            other_byte   <= 8'd0;
            blk_valid    <= 1'b0;
            blk_err_mask <= 16'd0;
        end else begin
            if (frame_end) busy <= 1'b1;
            else if (step == 5'd31) busy <= 1'b0;
            if (busy) step <= step + 5'd1;
            crc_frame <= frame_index == 4'd13;
            // A reflected CRC starts with the last bit of the second byte
            swapped   <= crc_frame && cfg_crc_refout;
            swap      <= step[3:0] == 4'd14 || (step == 5'd2 && swapped);
            half      <= step[4] ^ swapped;
            wr_valid  <= step[3:0] == 4'd4;

            // The control bytes are bytes 61 and 62 of the frame
            if (swap || (byte_valid && (byte_idx == 6'd61 || byte_idx == 6'd62))) begin
                wr_data    <= other_byte;
                other_byte <= swap ? wr_data : byte_data;
            end

            // The first block after a search is only confirmed by the frame that follows it.
            // Then its last frame completes each block.
            blk_valid <= (frame_end && first_block) || (step == 5'd31 && block_locked && due);
            if (busy && step == 5'd0) blk_err_mask <= {frame_err, blk_err_mask[15:1]};
        end
        if (frame_end) frame_err <= !(frame_bmc_ok && frame_parity_ok);
    end

    // ---- CRC ----
    // The bits reach the CRC one cycle after their step, in steps 9 to 16 and 25 to 0
    logic [15:0] crc;
    logic        at_first, at_last;  // first or last covered byte
    logic        covered;
    logic        shifting, start;
    logic [2:0]  bit_no;
    logic        data_bit, xor_bit;
    logic        difference;

    always_comb begin
        bit_no     = step[2:0] ^ {3{!(crc_frame ? cfg_crc_refout : cfg_crc_refin)}};
        difference = data_bit ^ crc[15];
    end

    always_ff @(posedge clk) begin
        at_first <= wr_idx == cfg_crc_first;
        at_last  <= wr_idx == cfg_crc_last;
        data_bit <= wr_data[bit_no];
        xor_bit  <= cfg_crc_xorout[{!half, bit_no}];
        start    <= step[3:0] == 4'd5;
        shifting <= !rst && step[3] && (covered || crc_frame);

        if (start) covered <= at_first || (covered && wr_idx != 5'd0);
        else if (step[3:0] == 4'd0 && at_last) covered <= 1'b0;

        if (start && at_first) crc <= cfg_crc_init;
        else if (shifting)
            crc <= {crc[14:0], 1'b0} ^ ({16{difference && !crc_frame}} & cfg_crc_poly);

        // In the CRC frame, the bits of the result leave the register from the top
        if (rst) blk_crc_ok <= 1'b0;
        else if (crc_frame && step == 5'd2) blk_crc_ok <= 1'b1;
        else if (shifting && crc_frame && difference != xor_bit) blk_crc_ok <= 1'b0;
    end
endmodule

`default_nettype wire
