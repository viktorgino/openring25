// SPDX-License-Identifier: Apache-2.0
// Loop filter of a TimingSlave, specs/gateware.md section 7.3 and specs/clocking_cdr.md
// section 5.3.
//
// All sums are formed bit by bit, lowest bit first, with a weight of 2**-15 for bit 0. Three
// one-bit adders in a row work on them:
//   update:  integral <= integral + (e << ki),  trim <= the same + (e << (kp + 8))
//   slip:    trim <= trim + 32 * slip * gain,   integral <= trim
//            32 * 7938 = 2**18 - 2**13 + 2**6,  32 * 8640 = 2**18 + 2**14 - 2**11
//   manual:  trim <= run_manual_trim,           integral <= trim
// If the integral leaves the trim range, the trim does so too, because both terms of an update
// have the same sign. Then both get the limit.
`default_nettype none

(* keep_hierarchy *)  // specs/gateware.md section 3.4
module or25_clock_loop (
    input  wire         clk,
    input  wire         rst,
    input  wire         run_rate,
    input  wire         run_manual,
    input  wire  [16:0] run_manual_trim,
    input  wire  [3:0]  run_fast_kp,
    input  wire  [3:0]  run_fast_ki,
    input  wire  [3:0]  run_narrow_kp,
    input  wire  [3:0]  run_narrow_ki,
    input  wire         locked,
    input  wire         sum_valid,
    input  wire  [16:0] sum,
    input  wire         slip_valid,
    input  wire  [15:0] slip,
    output logic [16:0] trim,
    output logic        align,
    output logic [2:0]  state,
    output logic        ready
);
    localparam logic [2:0] MANUAL  = 3'd0;
    localparam logic [2:0] HOLD    = 3'd1;
    localparam logic [2:0] MEASURE = 3'd2;
    localparam logic [2:0] FAST    = 3'd3;
    localparam logic [2:0] TRACK   = 3'd4;

    localparam logic [4:0]  FAST_UPDATES = 5'd16;
    localparam logic [16:0] LIMIT        = 17'd60000;
    localparam logic [16:0] NEG_LIMIT    = -LIMIT;

    localparam logic [2:0] IDLE   = 3'd0;  // waits for an event
    localparam logic [2:0] DECIDE = 3'd1;  // looks at the value that came with it
    localparam logic [2:0] ADD    = 3'd2;
    localparam logic [2:0] STORE  = 3'd3;  // new trim
    localparam logic [2:0] RELOAD = 3'd4;  // integral <= trim

    logic [2:0] phase;
    logic       is_manual, is_slip;  // what the sum is for, else an update
    logic       rate;
    logic       wide;                // gains of the wide loop
    logic [3:0] kp, ki;

    // ---- Decisions on an error sum ----
    // value[17:1] is the sum, the slip count or the manual trim. The 0 below it lets a shift
    // begin one cycle before its first bit is needed.
    logic [17:0] value;
    // The limits are 512 = 0x200 and 1280 = 0x500 for the sum. They are written as logic, since
    // a comparison would use a carry chain.
    logic [16:8] size;               // upper bits of |e|, or of |e| - 1 for a negative e
    logic        size_full;          // the lower 8 bits of |e| - 1 are all 1
    logic        over_4, over_10;    // the mean error is at least 4 or 10 UIs

    always_comb begin
        size      = value[17:9] ^ {9{value[17]}};
        size_full = value[17] && value[8:1] == 8'd0;
        over_4    = size[16:9] != 8'd0 || (size[8] && size_full);
        over_10   = size[16:11] != 6'd0 || (size[10] && (size[9:8] != 2'd0 || size_full));
        wide      = state == FAST || over_4;
    end

    // ---- State ----
    logic       skip_slip;
    logic [1:0] skip_updates;
    logic [4:0] updates_left, next_updates_left;
    logic       adding_done, integral_over, trim_over;

    always_comb next_updates_left = (over_4 ? FAST_UPDATES : updates_left) - 5'd1;

    always_ff @(posedge clk) begin
        align <= 1'b0;
        if (rst) begin
            phase        <= IDLE;
            state        <= HOLD;
            is_manual    <= 1'b0;
            is_slip      <= 1'b0;
            skip_slip    <= 1'b0;
            skip_updates <= 2'd0;
            updates_left <= 5'd0;
        end else begin
            case (phase)
                IDLE: begin
                    is_slip   <= 1'b0;
                    is_manual <= run_manual;
                    if (run_manual) begin
                        // Again and again, so that no change of the manual trim is missed
                        state <= MANUAL;
                        phase <= ADD;
                    end else if (!locked) begin
                        state <= HOLD;
                    end else if (state == MANUAL || state == HOLD) begin
                        state     <= MEASURE;
                        skip_slip <= 1'b0;
                        phase     <= RELOAD;
                    end else if (state == MEASURE ? slip_valid : sum_valid) begin
                        phase <= DECIDE;
                    end
                end
                DECIDE: begin
                    phase <= IDLE;
                    if (state == MEASURE) begin
                        skip_slip <= 1'b0;
                        if (!skip_slip) begin
                            state        <= FAST;
                            updates_left <= FAST_UPDATES;
                            skip_updates <= 2'd2;
                            is_slip      <= 1'b1;
                            phase        <= ADD;
                        end
                    end else if (skip_updates != 2'd0) begin
                        align        <= skip_updates == 2'd2;
                        skip_updates <= skip_updates - 2'd1;
                    end else if (over_10) begin
                        state     <= MEASURE;
                        skip_slip <= 1'b1;
                        phase     <= RELOAD;  // the next slip count starts from the trim alone
                    end else begin
                        phase <= ADD;
                        if (wide) begin
                            updates_left <= next_updates_left;
                            state        <= next_updates_left == 5'd0 ? TRACK : FAST;
                        end
                    end
                end
                ADD:     if (adding_done) phase <= STORE;
                STORE:   phase <= integral_over || is_slip || is_manual ? RELOAD : IDLE;
                default: phase <= IDLE;
            endcase
        end
    end

    // The first sum in FAST asks for the alignment, and with the second one it has been done
    always_ff @(posedge clk)
        ready <= !rst && (state == FAST || state == TRACK) && skip_updates == 2'd0;

    always_ff @(posedge clk) begin
        if (phase == DECIDE) begin
            rate <= run_rate;
            kp   <= wide ? run_fast_kp : run_narrow_kp;
            ki   <= wide ? run_fast_ki : run_narrow_ki;
        end
    end

    // ---- Counter ----
    // Bit n of the sums is formed while step is n + 1. An update ends with bit 31. A slip count
    // may exceed the range by far, so its sum has 35 bits. After that it moves on for 17 more
    // cycles, to where the trim is loaded from.
    logic [5:0] step;
    logic       value_moves, moves, trim_bits, copying;

    always_comb begin
        adding_done = step == (is_slip ? 6'd52 : 6'd32);
        moves       = phase == ADD && step != 6'd0;
        copying     = step[5] && step[4:2] != 3'd0;  // from 36 on
        trim_bits   = step[5:4] != 2'd0 && !copying;  // weight of the trim's bits and above
    end

    always_ff @(posedge clk) begin
        if (phase == ADD) step <= step + 6'd1;
        else step <= phase == IDLE && run_manual ? 6'd15 : 6'd0;
    end

    // ---- Registers that shift ----
    // value waits until bit ki and term until bit kp + 8, so the time of the first shift does
    // the multiplication. term is at first a second copy of the error sum. From bit 15 on, the
    // new trim follows it. For a slip count, value and term form one long register, and the
    // three products are taken from three places in it.
    logic [31:0] integral;
    logic [16:0] term;
    logic        value_started, term_started, term_moves, term_in;
    logic        base, add1, add2, add3, sum1, sum2, sum3, carry1, carry2, carry3;

    always_comb begin
        value_moves = value_started || step == {2'd0, ki};
        term_moves  = term_started || step == {2'd0, kp} + 6'd8 || step[5:4] != 2'd0;
        if (is_slip || is_manual) begin
            value_moves = moves;
            term_moves  = moves;
        end

        base = is_slip && step[5] ? trim[16] : integral[0] && !is_manual;
        add1 = is_slip ? term[0] : value[0];
        add2 = !is_slip ? term[0] : rate ? term[4] : !term[5];
        add3 = is_slip && (rate ? !term[7] : term[12]);
        sum1 = base ^ add1 ^ carry1;
        sum2 = sum1 ^ add2 ^ carry2;
        sum3 = sum2 ^ add3 ^ carry3;

        if (copying) term_in = integral[12];
        else if (is_slip) term_in = value[0];
        else term_in = trim_bits ? sum3 : term[16];
    end

    always_ff @(posedge clk) begin
        if (phase == IDLE) begin
            value <= {run_manual ? run_manual_trim : state == MEASURE ? {slip[15], slip} : sum,
                      1'b0};
        end else if (phase == ADD && value_moves) begin
            value <= {value[17], value[17:1]};
        end

        if (phase == IDLE) term <= 17'd0;
        else if (phase == DECIDE && state != MEASURE) term <= value[16:0];
        else if (phase == ADD && term_moves) term <= {term_in, term[16:1]};

        value_started <= phase == ADD && value_moves;
        term_started  <= phase == ADD && term_moves;

        if (moves) begin
            carry1 <= (base & add1) | (base & carry1) | (add1 & carry1);
            carry2 <= (sum1 & add2) | (sum1 & carry2) | (add2 & carry2);
            carry3 <= (sum2 & add3) | (sum2 & carry3) | (add3 & carry3);
        end else begin
            // An inverted term needs a carry to become a negative one
            carry1 <= 1'b0;
            carry2 <= is_slip && !rate;
            carry3 <= is_slip && rate;
        end
    end

    // ---- Limits ----
    // Compared bit by bit with 60000 and -60000. The last bit that differs decides.
    logic limit_bit, neg_limit_bit;
    logic trim_neg, trim_gt_max, trim_gt_min, integral_ge_max, integral_gt_min;

    always_comb begin
        limit_bit     = !step[5] && LIMIT[{1'b0, step[3:0]}];
        neg_limit_bit = step[5] || NEG_LIMIT[{1'b0, step[3:0]}];
        trim_over     = trim_neg ? !trim_gt_min : trim_gt_max;
        integral_over = integral[31] ? !integral_gt_min : integral_ge_max;
    end

    always_ff @(posedge clk) begin
        if (phase == IDLE) begin
            trim_gt_max     <= 1'b0;
            trim_gt_min     <= 1'b1;
            integral_ge_max <= 1'b1;  // the bits below may be set, so equal is too much
            integral_gt_min <= 1'b1;
        end else if (trim_bits) begin
            trim_neg <= sum3;
            if (sum3 != limit_bit) trim_gt_max <= sum3;
            if (sum3 != neg_limit_bit) trim_gt_min <= sum3;
            if (sum1 != limit_bit) integral_ge_max <= sum1;
            if (sum1 != neg_limit_bit) integral_gt_min <= sum1;
        end
    end

    always_ff @(posedge clk) begin
        if (rst) trim <= 17'd0;
        else if (phase == STORE) begin
            if (!trim_over) trim <= term;
            else trim <= trim_neg ? NEG_LIMIT : LIMIT;
        end

        if (rst) integral <= 32'd0;
        else if (phase == RELOAD) integral <= {trim, 15'd0};
        else if (moves) integral <= {is_slip ? sum3 : sum1, integral[31:1]};
    end
endmodule

`default_nettype wire
