// SPDX-License-Identifier: Apache-2.0
// Phase and frequency detector, specs/gateware.md section 2.5.
`default_nettype none

module or25_pfd (
    input  wire         clk,
    input  wire         rst,
    input  wire         locked,
    input  wire         checkpoint,
    input  wire         early,
    input  wire         late,
    input  wire         align,
    input  wire  [9:0]  cfg_target_offset,
    input  wire  [8:0]  cfg_settle_limit,
    input  wire  [11:0] cfg_settle_frames,
    input  wire  [11:0] cfg_slip_frames,
    output logic [9:0]  local_cnt,
    output logic        local_start,  // local_cnt is 0
    output logic [9:0]  phase_err,
    output logic        phase_valid,
    output logic [15:0] slip,
    output logic        slip_valid,
    output logic        settled
);
    // ---- Local frame counter ----
    logic [9:0] align_cnt;      // registered: settings change only in reset
    logic       align_zero;     // align_cnt is 0
    logic       align_pending;
    logic       result, load;

    always_comb begin
        result = locked && checkpoint;
        load   = result && (align || align_pending);
    end

    always_ff @(posedge clk) begin
        align_cnt  <= cfg_target_offset + 10'd1;
        align_zero <= cfg_target_offset == 10'd1023;
        if (rst) begin
            local_cnt     <= 10'd0;
            local_start   <= 1'b1;
            align_pending <= 1'b0;
        end else begin
            // Gates instead of a multiplexer: with a constant target offset, Yosys would turn
            // that into different reset signals for each bit, which breaks up the carry chain
            local_cnt     <= ((local_cnt + 10'd1) & ~{10{load}}) | (align_cnt & {10{load}});
            local_start   <= load ? align_zero : local_cnt == 10'd1023;
            align_pending <= (align || align_pending) && !result;
        end
    end

    // ---- Stage 1: phase error and slip step ----
    logic       lock1, result1, early1, late1;
    logic [9:0] err1;

    always_ff @(posedge clk) begin
        err1 <= cfg_target_offset - local_cnt;
        if (rst) begin
            lock1   <= 1'b0;
            result1 <= 1'b0;
            early1  <= 1'b0;
            late1   <= 1'b0;
        end else begin
            lock1   <= locked;
            result1 <= result;
            early1  <= early && !late;
            late1   <= late && !early;
        end
    end

    // ---- Stage 2: range check and slip sum ----
    // One step per cycle and 4095 frames of about 1024 cycles need 24 bits
    logic               lock2, result2, in_range2;
    logic        [9:0]  err2;
    logic signed [23:0] slip_sum, slip_step;
    logic               below_max, below_min;
    logic        [9:0]  unused_max, unused_min;
    logic        [8:0]  limit_less1;   // registered setting
    logic               window_end;  // this result ends a window or opens the first one
    logic               window_end_next;

    always_comb begin
        // Only the signs of the differences matter
        {below_max, unused_max} = {err1[9], err1} - {2'b00, cfg_settle_limit};
        {below_min, unused_min} = {err1[9], err1} + {2'b00, limit_less1};
        slip_step = {{23{late1}}, early1 || late1};
    end

    always_ff @(posedge clk) begin
        limit_less1 <= cfg_settle_limit - 9'd1;
        err2        <= err1;
        in_range2   <= below_max && !below_min;
        if (rst) begin
            lock2      <= 1'b0;
            result2    <= 1'b0;
            window_end <= 1'b0;
            slip_sum   <= 24'sd0;
        end else begin
            lock2      <= lock1;
            result2    <= result1;
            window_end <= result1 && window_end_next;
            if (!lock1) slip_sum <= 24'sd0;
            else slip_sum <= (window_end ? 24'sd0 : slip_sum) + slip_step;
        end
    end

    // ---- Stage 3: frame counters and results ----
    logic [11:0] window_left;            // results until the window ends
    logic        window_open;
    logic        two_left, window_last;  // window_left is 2, or the next result ends a window
    logic        one_frame, two_frames;  // registered settings
    logic [11:0] settle_left;            // good frames that are still missing
    logic        settle_done;            // settle_left is 0
    logic        too_high, too_low;

    always_comb begin
        if (!lock2) window_end_next = 1'b1;
        else if (window_end) window_end_next = one_frame;
        else if (result2) window_end_next = two_left;
        else window_end_next = window_last;
        // The limit is -32767, so -32768 is also too low
        too_low  = slip_sum[23] && (slip_sum[22:15] != 8'hFF || slip_sum[14:0] == 15'd0);
        too_high = !slip_sum[23] && slip_sum[22:15] != 8'd0;
    end

    always_ff @(posedge clk) begin
        one_frame  <= cfg_slip_frames == 12'd1;
        two_frames <= cfg_slip_frames == 12'd2;
        if (rst) begin
            phase_err   <= 10'd0;
            phase_valid <= 1'b0;
            slip        <= 16'd0;
            slip_valid  <= 1'b0;
            settled     <= 1'b0;
            settle_left <= cfg_settle_frames;
            settle_done <= 1'b0;
            window_open <= 1'b0;
            window_last <= 1'b1;
            two_left    <= 1'b0;
            window_left <= cfg_slip_frames;
        end else begin
            phase_valid <= result2;
            slip_valid  <= window_end && window_open;
            if (result2) phase_err <= err2;
            if (window_end && window_open)
                slip <= too_high ? 16'h7FFF : too_low ? 16'h8001 : slip_sum[15:0];

            window_last <= window_end_next;
            if (!lock2) begin
                settled     <= 1'b0;
                settle_left <= cfg_settle_frames;
                settle_done <= 1'b0;
                window_open <= 1'b0;
            end else if (result2) begin
                window_open <= 1'b1;
                window_left <= window_end ? cfg_slip_frames : window_left - 12'd1;
                two_left    <= window_end ? two_frames : window_left == 12'd3;
                settled     <= in_range2 && (settle_done || settle_left == 12'd1);
                settle_done <= in_range2 && (settle_done || settle_left == 12'd1);
                if (!in_range2) settle_left <= cfg_settle_frames;
                else if (!settle_done) settle_left <= settle_left - 12'd1;
            end
        end
    end
endmodule

`default_nettype wire
