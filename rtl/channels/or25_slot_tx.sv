// SPDX-License-Identifier: Apache-2.0
// Captured words into the frames that are sent, specs/gateware.md section 5.4.
// A table with one entry for each byte of the frame answers the requests. The table for the
// next frame is made in the last cycles before the tick: first cleared, then filled slot by
// slot, so that the higher slot wins.
`default_nettype none

module or25_slot_tx (
    input  wire         clk,
    input  wire         rst,
    input  wire  [9:0]  ui_cnt,
    input  wire         ui_start,
    input  wire         run_en,
    input  wire         bd_valid,
    input  wire  [3:0]  bd,
    output wire  [2:0]  map_slot,   // map_entry is its entry, one cycle later
    input  wire  [7:0]  map_entry,
    input  wire         run_lsb_first,
    input  wire         cap_valid,
    input  wire  [2:0]  cap_idx,
    input  wire  [31:0] cap_word,
    input  wire         ins_req,
    input  wire  [5:0]  ins_idx,
    output logic [7:0]  ins_mask,
    output logic [7:0]  ins_data
);
    logic tick, tick_q, start;
    always_comb tick = ui_start;
    always_ff @(posedge clk) begin
        tick_q <= tick;
        start  <= ui_cnt == 10'd889;
    end

    // ---- Captured words ----
    // The last word of a frame comes at most 80 cycles after the next tick, and the first word
    // of the next frame at least 131 cycles after it. The halves change places in between.
    logic        fill;       // half of the memory to fill
    logic        swap_waits, swap_time, swap;
    logic [7:0]  got, have;  // slots with a word in the half to fill and in the full one
    logic [31:0] word_q;
    (* ram_style = "block" *) logic [31:0] words [0:15];

    always_comb swap = swap_waits && swap_time;

    always_ff @(posedge clk) begin
        swap_time <= ui_cnt[9:5] >= 5'd3;
        if (rst) begin
            fill       <= 1'b0;
            swap_waits <= 1'b0;
            got        <= 8'd0;
            have       <= 8'd0;
        end else begin
            swap_waits <= tick || (swap_waits && !swap);
            if (cap_valid) got[cap_idx] <= 1'b1;
            if (swap) begin
                fill <= !fill;
                have <= got;
                got  <= 8'd0;
            end
        end
    end

    // ---- Steps ----
    // 0 to 63 clear the table, 72 to 79 look at the settings, 80 to 111 are 4 for each slot.
    // Counted separately, so that a jump of ui_cnt leaves the table complete or marked as not
    // complete.
    logic       busy, complete;
    logic [6:0] step, next_step;
    logic       clear0, place0, look;

    always_comb begin
        next_step = step + 7'd1;

        clear0 = busy && !step[6];
        place0 = busy && step[6] && (step[5] ^ step[4]);
        look   = step[6:3] == 4'b1001;
    end

    always_ff @(posedge clk) begin
        if (rst || tick_q) begin
            busy     <= 1'b0;
            complete <= 1'b0;
            step     <= 7'd0;
        end else if (start) begin
            busy     <= 1'b1;
            complete <= 1'b0;
            step     <= 7'd0;
        end else if (busy) begin
            step <= next_step;
            if (step == 7'd127) begin
                busy     <= 1'b0;
                complete <= 1'b1;
            end
        end
    end

    // ---- Stage 1: settings of the slot ----
    assign map_slot = {next_step[5], next_step[3:2]};

    logic [3:0] bd_q;  // 0: change nothing
    logic       lsb_first;
    logic [1:0] size_less1;
    logic [5:0] first;
    logic       clear1, place1;
    logic [5:0] step1;
    wire  [2:0] slot1 = {step1[5], step1[3:2]};

    always_ff @(posedge clk) begin
        if (look) begin
            bd_q      <= run_en && bd_valid && bd >= 4'd6 ? bd : 4'd0;
            lsb_first <= run_lsb_first;
        end
        if (step[1:0] == 2'd0) {size_less1, first} <= map_entry;
        clear1 <= clear0;
        place1 <= place0;
        step1  <= step[5:0];
    end

    // ---- Stage 2: number of the byte in the frame, and the word ----
    // From the last byte of the sample to the first one: if the last one is still in the
    // streaming part, all are
    logic [1:0] offset;
    logic [6:0] number;
    logic [1:0] from_top;
    logic       have_q;
    logic       clear2, place2, last2, on2;

    always_comb offset = size_less1 - step1[1:0];

    always_ff @(posedge clk) begin
        if (cap_valid) words[{fill, cap_idx}] <= cap_word;
        word_q   <= words[{!fill, slot1}];
        have_q   <= have[slot1];
        number   <= clear1 ? {1'b0, step1} : {1'b0, first} + {5'd0, offset};
        from_top <= lsb_first ? step1[1:0] : offset;
        clear2   <= clear1;
        place2   <= place1 && step1[1:0] <= size_less1;
        last2    <= step1[1:0] == 2'd0;
        on2      <= first != 6'd0;
    end

    // ---- Stage 3: entry of the table ----
    logic       clear3, place3, last3, fits3;
    logic       usable, usable_q;
    logic [5:0] entry;
    logic [7:0] value;

    always_comb usable = last3 ? fits3 : usable_q;

    always_ff @(posedge clk) begin
        clear3   <= clear2;
        place3   <= place2;
        last3    <= last2;
        fits3    <= on2 && number <= {1'b0, bd_q, 2'd0};
        usable_q <= usable;
        entry    <= number[5:0];
        if (clear2 || !have_q) value <= 8'd0;
        else case (from_top)
            2'd0:    value <= word_q[31:24];
            2'd1:    value <= word_q[23:16];
            2'd2:    value <= word_q[15:8];
            default: value <= word_q[7:0];
        endcase
    end

    logic       send;  // half of the table that is being sent
    logic [8:0] table_q;
    (* ram_style = "block" *) logic [8:0] entries [0:127];

    always_ff @(posedge clk) begin
        if (clear3 || (place3 && usable)) entries[{!send, entry}] <= {!clear3, value};
        table_q <= entries[{send, ins_idx}];
    end

    // ---- Answers ----
    logic table_ok, answer;

    always_ff @(posedge clk) begin
        if (rst) begin
            send     <= 1'b0;
            table_ok <= 1'b0;
            answer   <= 1'b0;
        end else begin
            answer <= ins_req && table_ok;
            if (tick) begin
                send     <= !send;
                table_ok <= complete && !tick_q;
            end
        end
    end

    always_comb begin
        ins_mask = {8{answer && table_q[8]}};
        ins_data = table_q[7:0] & {8{answer}};
    end
endmodule

`default_nettype wire
