// SPDX-License-Identifier: Apache-2.0
// Records of received frames, specs/gateware.md section 5.6.
// The control bytes are the last ones of a frame but the first ones of its record. So the
// whole frame is stored, and its record is written while the next frame comes in.
`default_nettype none

module or25_capture (
    input  wire         clk,
    input  wire         rst,
    input  wire         run_streaming,
    input  wire         run_packet,
    input  wire         run_control,
    input  wire         byte_valid,
    input  wire  [5:0]  byte_idx,
    input  wire  [7:0]  byte_data,
    input  wire         frame_end,
    input  wire  [1:0]  frame_pre,
    input  wire         frame_bmc_ok,
    input  wire         frame_parity_ok,
    input  wire  [3:0]  frame_bd,
    input  wire         lost,
    output logic        rec_valid,
    output logic [31:0] rec_data,
    output logic        rec_commit,
    output logic [31:0] rec_header,
    output logic        rec_abort
);
    // ---- Frame that is coming in ----
    logic       fill;       // half of the memory for it
    logic       has_start;  // byte 0 was there
    logic       streaming_in, packet_in, control_in;
    logic       start;      // of a record

    always_comb start = frame_end && has_start && (streaming_in || packet_in || control_in);

    always_ff @(posedge clk) begin
        if (byte_valid && byte_idx == 6'd0) begin
            streaming_in <= run_streaming;
            packet_in    <= run_packet;
            control_in   <= run_control;
        end
        if (rst) begin
            fill      <= 1'b0;
            has_start <= 1'b0;
        end else begin
            if (frame_end) fill <= !fill;
            if (frame_end || lost) has_start <= 1'b0;
            else if (byte_valid && byte_idx == 6'd0) has_start <= 1'b1;
        end
    end

    // ---- Memory ----
    // Byte b goes to place b + 3. Then word w of a record without gaps is at 4w to 4w + 3:
    // w = 0 has the control bytes and byte 63, and w = 1 to 15 have the payload.
    logic       busy;
    logic [4:0] item;       // word of the record, the header at last
    logic [2:0] step;       // two cycles for each byte
    logic [5:0] wr_place, rd_place;
    logic [7:0] rd_q;
    (* ram_style = "block" *) logic [7:0] mem [0:127];

    always_comb begin
        wr_place = byte_idx + 6'd3;
        // The header needs only byte 63, which must be there in the last step
        rd_place = {item[3:0], step[2], step[1] && !item[4]};
    end

    always_ff @(posedge clk) begin
        if (byte_valid) mem[{fill, wr_place}] <= byte_data;
        rd_q <= mem[{!fill, rd_place}];
    end

    // ---- Record of the last complete frame ----
    logic       streaming, packet, control;
    logic [1:0] pre;
    logic       bmc_ok, parity_ok;
    logic [3:0] bd;
    logic       unsplit;      // boundary descriptor below 6
    logic [7:0] sequence_no;  // starts below 0, because frame_end counts before the use
    logic [4:0] count;        // words of the body
    logic       in_streaming;
    logic       wanted;       // this item is part of the record, valid from step 2 on
    logic       word_end;
    logic [31:0] word;

    always_comb begin
        word_end   = busy && step == 3'd7;
        rec_data   = word;
        rec_header = word;
        rec_abort  = 1'b0;    // nothing is written before the frame is complete
    end

    always_ff @(posedge clk) begin
        in_streaming <= item[3:0] <= bd;
        if (item[3:0] == 4'd0) wanted <= control;
        else if (unsplit) wanted <= streaming || packet;
        else wanted <= in_streaming ? streaming : packet;

        if (frame_end) begin
            streaming <= streaming_in;
            packet    <= packet_in;
            control   <= control_in;
            pre       <= frame_pre;
            bmc_ok    <= frame_bmc_ok;
            parity_ok <= frame_parity_ok;
            bd        <= frame_bmc_ok ? frame_bd : 4'd0;
            unsplit   <= frame_bd < 4'd6;
        end
        if (rst) begin
            busy        <= 1'b0;
            item        <= 5'd0;
            step        <= 3'd0;
            sequence_no <= 8'hFF;
            count       <= 5'd0;
            word        <= 32'd0;
            rec_valid   <= 1'b0;
            rec_commit  <= 1'b0;
        end else begin
            rec_valid  <= word_end && !item[4] && wanted;
            rec_commit <= word_end && item[4];
            if (frame_end) begin
                sequence_no <= sequence_no + 8'd1;
                busy        <= start;
                // After a line code error there is only the header
                {item, step} <= {!frame_bmc_ok, 7'd0};
                count        <= 5'd0;
            end else if (busy) begin
                {item, step} <= {item, step} + 8'd1;
                if (word_end && item[4]) busy <= 1'b0;
                if (word_end && !item[4] && wanted) count <= count + 5'd1;
            end
            if (item[4])
                word <= {count, bmc_ok, parity_ok, 1'b0, pre, 2'b00, bd,
                         rd_q[7:1] & {7{bmc_ok}}, 1'b0, sequence_no};
            else if (step[0])  // the control word ends with two zeros
                word <= {word[23:0], item[3:0] == 4'd0 && step[2] ? 8'd0 : rd_q};
        end
    end
endmodule

`default_nettype wire
