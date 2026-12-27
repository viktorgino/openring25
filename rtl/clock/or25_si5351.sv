// SPDX-License-Identifier: Apache-2.0
// Sets up the Si5351A over I2C and keeps its frequency at the trim, specs/gateware.md
// section 7.1 and specs/clocking_cdr.md section 5.3.
//
// All that happens on the bus is a list of steps in a block RAM. Each step takes one period of
// the clock line, also a start condition and the time between two transfers. Only the bits that
// depend on the rate and the trim come from elsewhere.
`default_nettype none

(* keep_hierarchy *)  // specs/gateware.md section 3.4
module or25_si5351 (
    input  wire         clk,
    input  wire         rst,
    input  wire         run_rate,
    input  wire  [16:0] run_trim,
    output logic        scl_low,
    output logic        sda_low,
    input  wire         scl_in,
    input  wire         sda_in,
    output logic        ready,
    output logic        fault
);
    // ---- Steps ----
    // With the top bit clear, a step sends one bit and the clock line goes low before it
    localparam logic [3:0] ONE       = 4'd0;   // also for reading a bit that does not matter
    localparam logic [3:0] ZERO      = 4'd1;
    localparam logic [3:0] ACK       = 4'd2;   // the chip must pull the line low
    localparam logic [3:0] BUSY      = 4'd3;   // reads whether the chip still starts up
    localparam logic [3:0] RATE      = 4'd4;   // 1 for 48 kHz
    localparam logic [3:0] DIV       = 4'd5;   // next bit of or25_si5351_divider
    localparam logic [3:0] DIV_ONE   = 4'd6;   // a 1 in place of the next bit
    localparam logic [3:0] START     = 4'd8;
    localparam logic [3:0] START_DIV = 4'd9;   // for the feedback divider, with a new trim
    localparam logic [3:0] FREE      = 4'd10;  // bus free. After a ZERO this is a stop condition.
    localparam logic [3:0] FREE_BUSY = 4'd11;  // from the beginning if the chip was busy
    localparam logic [3:0] FREE_DIV  = 4'd12;  // after set-up, back to START_DIV
    localparam logic [3:0] FREE_END  = 4'd13;  // set-up done, back to START_DIV

    function automatic logic [35:0] send(input logic [7:0] value);
        integer k;
        for (k = 0; k < 8; k = k + 1) send[4 * k + 4 +: 4] = value[k] ? ONE : ZERO;
        send[3:0] = ACK;
    endfunction

    localparam logic [7:0]  WRITE  = 8'hC0;  // address 0x60
    localparam logic [7:0]  READ   = 8'hC1;
    localparam logic [39:0] BEGIN  = {START, send(WRITE)};
    localparam logic [7:0]  FINISH = {ZERO, FREE};

    // The transfers are those of setup_writes in ref_model/or25_ref/clock.py
    localparam logic [4*266-1:0] STEPS_1 = {
        {9{ONE}}, FINISH,
        BEGIN, send(8'd0), FINISH,  // register 0
        START, send(READ), BUSY, {8{ONE}}, ZERO, FREE_BUSY,
        BEGIN, send(8'd3), send(8'hFF), FINISH,
        BEGIN, send(8'd16), {8{send(8'h80)}}, FINISH,
        BEGIN, send(8'd15), send(8'h00), FINISH,
        BEGIN, send(8'd183), send(8'h92), FINISH,
        BEGIN, send(8'd149), send(8'h00), FINISH
    };
    localparam logic [4*276-1:0] STEPS_2 = {
        START_DIV, send(WRITE), send(8'd26), send(8'h42), send(8'h40),  // P3[15:0]
        send(8'h00), {4{ZERO}}, {3{ONE}}, RATE, ACK,                    // P1[17:8]
        {8{DIV}}, ACK, {4{DIV_ONE}}, {4{DIV}}, ACK, {8{DIV}}, ACK, {8{DIV}}, ACK, ZERO, FREE_DIV,
        BEGIN, send(8'd42), send(8'h00), send(8'h01), send(8'h00), send(8'h10), {4{send(8'h00)}},
        FINISH,
        BEGIN, send(8'd16), send(8'h4F), FINISH,
        BEGIN, send(8'd177), send(8'hAC), FINISH,
        BEGIN, send(8'd3), send(8'hFE), ZERO, FREE_END
    };
    localparam int LENGTH = ($bits(STEPS_1) + $bits(STEPS_2)) / 4;
    localparam logic [4*LENGTH-1:0] STEPS = {STEPS_1, STEPS_2};
    localparam logic [9:0] DIV_STEP = 10'($bits(STEPS_1) / 4);  // number of the START_DIV

    // Reads as ONE for the first microseconds after configuration, which does no harm at step 0
    (* rom_style = "block" *) logic [3:0] steps [0:1023];
    initial begin
        for (int k = 0; k < 1024; k = k + 1)
            steps[k] = k < LENGTH ? STEPS[4 * (LENGTH - 1 - k) +: 4] : ONE;
    end

    logic [9:0] step_no;
    logic [3:0] step;
    always_ff @(posedge clk) step <= steps[step_no];

    // ---- Lines ----
    logic scl, sda;
    or25_sync_bits #(.WIDTH(2)) sync (.clk, .d({scl_in, sda_in}), .q({scl, sda}));

    // ---- Phases of a step ----
    // In clock cycles, for 28.8 MHz: low for 46 (1.6 us), high for at least 28 (0.97 us), and
    // data changes 11 (0.38 us) after the falling edge. A period is at least 75 (2.6 us).
    localparam logic [2:0] HOLD  = 3'd0;  // clock goes low, data stays
    localparam logic [2:0] SETUP = 3'd1;  // data changes
    localparam logic [2:0] RISE  = 3'd2;  // clock released, until it is high
    localparam logic [2:0] HIGH  = 3'd3;
    localparam logic [2:0] PAUSE = 3'd4;  // after a fault

    localparam logic [5:0] SCL_FALL  = 6'd2;   // the first cycle in which step is the new one
    localparam logic [5:0] HOLD_END  = 6'd13;
    localparam logic [5:0] SETUP_END = 6'd34;
    localparam logic [5:0] HIGH_END  = 6'd23;

    logic [2:0]  phase;
    logic [17:0] timer;    // 2**17 cycles are 4.6 to 6.8 ms
    logic        waiting;  // set up, and nothing new to send: HOLD begins again
    logic        rate, set_up, busy;
    logic        phase_end, new_data, step_end, bad_level, too_long, restart;
    logic        trim_new, div_bit;

    always_comb begin
        too_long = timer[17];
        case (phase)
            HOLD:    phase_end = timer[5:0] == HOLD_END;
            SETUP:   phase_end = timer[5:0] == SETUP_END;
            RISE:    phase_end = scl;
            HIGH:    phase_end = timer[5:0] == HIGH_END;
            default: phase_end = too_long;
        endcase
        step_end = phase == HIGH && phase_end;
        waiting  = phase == HOLD && phase_end && step == START_DIV && set_up && !trim_new;
        new_data = phase == HOLD && phase_end && !waiting;

        case (step)
            ACK:                                  bad_level = sda;
            FREE, FREE_BUSY, FREE_DIV, FREE_END:  bad_level = !sda;
            default:                              bad_level = 1'b0;
        endcase

        // The rate is looked at between transfers only
        restart = phase == PAUSE && phase_end;
        if (waiting) restart = run_rate != rate;
        if (step_end && step[3] && step[2:1] != 2'b00)
            restart = run_rate != rate || (step == FREE_BUSY && busy);
    end

    always_ff @(posedge clk) begin
        fault <= 1'b0;
        ready <= set_up && run_rate == rate;
        timer <= phase_end ? 18'd0 : timer + 18'd1;

        if (phase == HOLD && timer[5:0] == SCL_FALL) scl_low <= !step[3];
        if (new_data) begin
            case (step)
                ZERO, START, START_DIV: sda_low <= 1'b1;
                RATE:                   sda_low <= !rate;
                DIV:                    sda_low <= !div_bit;
                default:                sda_low <= 1'b0;
            endcase
        end
        if (phase == SETUP && phase_end) scl_low <= 1'b0;
        if (step_end && step == BUSY) busy <= sda;

        case (phase)
            HOLD:    if (new_data) phase <= SETUP;
            SETUP:   if (phase_end) phase <= RISE;
            RISE:    if (phase_end) phase <= HIGH;
            default: if (phase_end) phase <= HOLD;
        endcase

        if (step_end) begin
            step_no <= step_no + 10'd1;
            if (step == FREE_END) set_up <= 1'b1;
            if (step == FREE_END || (step == FREE_DIV && set_up)) step_no <= DIV_STEP;
        end

        if (rst || restart) begin
            step_no <= 10'd0;
            set_up  <= 1'b0;
            rate    <= run_rate;
        end else if ((step_end && bad_level) || (phase == RISE && too_long)) begin
            fault   <= 1'b1;
            phase   <= PAUSE;
            timer   <= 18'd0;
            set_up  <= 1'b0;
            sda_low <= 1'b0;
        end
        if (rst) begin
            phase   <= HOLD;
            timer   <= 18'd0;
            scl_low <= 1'b0;
            sda_low <= 1'b0;
            ready   <= 1'b0;
        end
    end

    // ---- Feedback divider ----
    logic div_start, div_next;
    always_ff @(posedge clk) begin
        div_start <= !rst && new_data && step == START_DIV;
        div_next  <= !rst && new_data && (step == DIV || step == DIV_ONE);
    end

    or25_si5351_divider divider (
        .clk, .rst, .rate, .trim(run_trim),
        .start(div_start), .next(div_next),
        .trim_new, .result_bit(div_bit)
    );
endmodule

`default_nettype wire
