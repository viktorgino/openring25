// SPDX-License-Identifier: Apache-2.0
// Samples for the audio slots out of the frame buffer, specs/gateware.md section 5.2.
// Each slot takes 32 cycles: 8 to get ready, 4 for each of up to 4 bytes, 8 spare ones.
`default_nettype none

module or25_slot_rx (
    input  wire         clk,
    input  wire         rst,
    input  wire         ui_start,   // ui_cnt is 0
    input  wire         bd_valid,
    input  wire  [3:0]  bd,
    output wire  [2:0]  map_slot,   // map_entry is its entry, one cycle later
    input  wire  [7:0]  map_entry,
    input  wire         run_lsb_first,
    output logic [5:0]  rd_idx,
    input  wire  [7:0]  rd_data,
    input  wire         rd_active,
    output logic        slot_valid,
    output logic [2:0]  slot_idx,
    output logic [31:0] slot_word
);
    // ---- Steps ----
    // Counted from the tick, so that a jump of ui_cnt cannot spoil the order of the slots
    logic       tick, busy;
    logic [7:0] pos;    // slot, then step within the slot
    logic [2:0] slot;
    logic [4:0] step;
    logic       fetch;  // steps 8 to 23
    logic [1:0] n;      // byte of the slot word, the most significant one first

    always_comb begin
        {slot, step} = pos;
        slot_idx     = slot;
        fetch        = busy && (step[4] ^ step[3]);
        n            = {!step[3], step[2]};
    end

    always_ff @(posedge clk) begin
        tick <= !rst && ui_start;
        if (rst) begin
            busy <= 1'b0;
            pos  <= 8'd0;
        end else if (tick) begin
            busy <= 1'b1;
            pos  <= 8'd0;
        end else if (busy) begin
            busy <= pos != 8'd255;
            pos  <= pos + 8'd1;
        end
    end

    // ---- Settings ----
    assign map_slot = slot;
    logic [3:0] bd_q;  // 0: no streaming part
    logic       lsb_first;
    logic [1:0] size_less1;
    logic [5:0] first;

    always_ff @(posedge clk) begin
        if (pos[7:2] == 6'd0) begin
            bd_q      <= bd_valid && bd >= 4'd6 ? bd : 4'd0;
            lsb_first <= run_lsb_first;
        end
        if (step[4:3] == 2'd0) {size_less1, first} <= map_entry;
    end

    // ---- Bytes ----
    logic       past_64;  // carry of the byte number
    logic       in_sample, in_sample_q;
    logic [1:0] offset;
    logic       bad;      // the sample is not in the streaming part as a whole

    always_comb begin
        in_sample = n <= size_less1;
        offset    = lsb_first ? size_less1 - n : n;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            {past_64, rd_idx} <= 7'd0;
            in_sample_q       <= 1'b0;
            slot_valid        <= 1'b0;
        end else begin
            if (fetch && step[1:0] == 2'd0) begin
                {past_64, rd_idx} <= {1'b0, first} + {5'd0, offset};
                in_sample_q       <= in_sample;
            end
            // Not if a new frame begins here, after a jump of ui_cnt
            slot_valid <= busy && step == 5'd23 && !tick && !ui_start;
        end

        if (step[1:0] == 2'd1)
            bad <= (n != 2'd0 && bad) || first == 6'd0 || !rd_active ||
                   (in_sample_q && {past_64, rd_idx} > {1'b0, bd_q, 2'd0});

        if (rst) slot_word <= 32'd0;
        else if (fetch && step[1:0] == 2'd3)
            slot_word <= bad ? 32'd0 : {slot_word[23:0], rd_data & {8{in_sample_q}}};
    end
endmodule

`default_nettype wire
