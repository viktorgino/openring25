// SPDX-License-Identifier: Apache-2.0
// Payload of the last received frames for users of the local frame counter,
// specs/gateware.md section 5.1.
// The memory has 8 places for a frame. At most 6 are in use: the one being written, 4 waiting,
// and the one being read, which may be used for a second time.
`default_nettype none

module or25_frame_buffer (
    input  wire        clk,
    input  wire        rst,
    input  wire        byte_valid,
    input  wire  [5:0] byte_idx,
    input  wire  [7:0] byte_data,
    input  wire        frame_end,
    input  wire        frame_bmc_ok,
    input  wire        frame_parity_ok,
    input  wire        lost,
    input  wire        bd_valid,
    input  wire  [3:0] bd,
    input  wire  [9:0] ui_cnt,
    input  wire  [5:0] rd_idx,
    output logic [7:0] rd_data,
    output logic       rd_active,
    output logic       underflow,
    output logic       overflow
);
    // ---- Memory ----
    logic [2:0] wr_place, rd_place;
    logic [7:0] rd_q;
    (* ram_style = "block" *) logic [7:0] mem [0:511];

    always_ff @(posedge clk) begin
        if (byte_valid) mem[{wr_place, byte_idx}] <= byte_data;
        rd_q <= mem[{rd_place, rd_idx}];
        // Never needed. Saying so saves the logic for a defined result in the block RAM.
        if (byte_valid && {wr_place, byte_idx} == {rd_place, rd_idx}) rd_q <= 'x;
    end

    logic rd_ok;
    always_ff @(posedge clk) begin
        rd_ok <= !rst && rd_active && rd_idx != 6'd0 && rd_idx <= 6'd60;
        if (rst || !rd_ok) rd_data <= 8'd0;
        else rd_data <= rd_q;
    end

    // ---- When to push and tick ----
    // The boundary descriptor is looked at 4 cycles after the end of a frame. A tick waits until
    // "enough" is up to date after a push or another tick.
    logic [4:0] end_delay;
    logic       good, tick_waits, tick_next;
    logic       push, tick, bd_ok;

    always_comb begin
        push      = end_delay[4];
        tick_next = tick_waits && !tick && end_delay[4:3] == 2'd0;
    end

    always_ff @(posedge clk) begin
        bd_ok <= bd_valid && bd >= 4'd6;
        if (frame_end) good <= frame_bmc_ok && frame_parity_ok;
        if (rst) begin
            end_delay  <= 5'd0;
            tick_waits <= 1'b0;
            tick       <= 1'b0;
        end else begin
            end_delay  <= {end_delay[3:0], frame_end};
            tick_waits <= ui_cnt == 10'd0 || (tick_waits && !tick_next);
            tick       <= tick_next;
        end
    end

    // ---- Waiting frames ----
    // The next one in the lowest bits: place in the memory, and in bit 3 whether it is good
    logic [15:0] queue;
    logic [2:0]  count;
    logic        running, can_repeat;
    logic        full, pop;
    logic        enough;    // frames for a tick
    logic [2:0]  next_place;

    always_comb begin
        full = count == 3'd4;
        pop  = tick && bd_ok && enough;
        // Never the place that is being read, even if there is no tick for a long time
        next_place = wr_place + (wr_place + 3'd1 == rd_place ? 3'd2 : 3'd1);
    end

    always_ff @(posedge clk) begin
        enough <= running ? count != 3'd0 : count >= 3'd2;

        if (pop) queue <= {4'd0, queue[15:4]};
        else if (push) begin
            if (count == 3'd0 || full) queue[3:0] <= {good, wr_place};
            if (count == 3'd1) queue[7:4]   <= {good, wr_place};
            if (count == 3'd2) queue[11:8]  <= {good, wr_place};
            if (count == 3'd3) queue[15:12] <= {good, wr_place};
        end

        if (rst) begin
            count      <= 3'd0;
            running    <= 1'b0;
            can_repeat <= 1'b0;
            wr_place   <= 3'd0;
            rd_place   <= 3'd0;
            rd_active  <= 1'b0;
            underflow  <= 1'b0;
            overflow   <= 1'b0;
        end else begin
            underflow <= tick && bd_ok && running && !enough;
            overflow  <= push && bd_ok && full;
            if (push) begin
                if (!bd_ok) count <= 3'd0;
                else count <= full ? 3'd1 : count + 3'd1;
                if (!bd_ok || full) begin
                    running    <= 1'b0;
                    can_repeat <= 1'b0;
                end
                if (bd_ok && good) wr_place <= next_place;
            end else if (pop) begin
                count      <= count - 3'd1;
                running    <= 1'b1;
                can_repeat <= queue[3];
                rd_active  <= queue[3] || can_repeat;
                if (queue[3]) rd_place <= queue[2:0];
            end else if (tick) begin
                rd_active <= 1'b0;
                if (!bd_ok) count <= 3'd0;
                if (!bd_ok || running) begin  // running: the buffer is empty
                    running    <= 1'b0;
                    can_repeat <= 1'b0;
                end
            end
        end
    end

    wire unused_lost = lost;  // seen through bd_valid
endmodule

`default_nettype wire
