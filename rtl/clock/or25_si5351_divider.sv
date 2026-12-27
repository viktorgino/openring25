// SPDX-License-Identifier: Apache-2.0
// Registers 30 to 33 of the Si5351A, the only ones that depend on the trim: P1[7:0],
// P3[19:16] with P2[19:16], P2[15:8] and P2[7:0].
// Model: feedback_registers in ref_model/or25_ref/clock.py.
//
// With b' = b + trim and c = 1000000, the registers need q and p2 with 128 b' = q c + p2 and
// 0 <= p2 < c. In the 32 bits of result, P2 is in bits 19 to 0 and P1[7:0], which is q plus 128
// at 48 kHz, in bits 31 to 24. It starts with a q that is too high, so that p2 is below 0. Then
// q goes down by 1 and p2 up by c until p2 is not negative any more. That takes at most 9
// additions, done bit by bit. Bits 23 to 20 are for P3 and stay 0: the user sends its own.
`default_nettype none

module or25_si5351_divider (
    input  wire        clk,
    input  wire        rst,
    input  wire        rate,
    input  wire [16:0] trim,
    input  wire        start,     // take a new trim. The result is there 400 cycles later.
    input  wire        next,      // go to the next bit, at least 32 cycles apart
    output logic       trim_new,  // trim is not the one taken last. Valid with the result.
    output logic       result_bit // the highest bit first
);
    localparam logic [31:0] C = 32'd1_000_000;

    // Value for trim = 0: rate in bit 31, q in bits 30 to 24, and 128 b - q c. The two values
    // of q for each rate are for a trim from 0 on, and for one below 0.
    function automatic logic [31:0] first_value(input logic [31:0] top, input logic [31:0] b,
                                                input logic [31:0] q);
        first_value = top + (q << 24) + (b << 7) - q * C;
    endfunction
    localparam logic [31:0] START_44K1     = first_value(32'd0, 32'd514048, 32'd74);
    localparam logic [31:0] START_44K1_NEG = first_value(32'd0, 32'd514048, 32'd66);
    localparam logic [31:0] START_48K      = first_value(32'h8000_0000, 32'd389440, 32'd58);
    localparam logic [31:0] START_48K_NEG  = first_value(32'h8000_0000, 32'd389440, 32'd50);
    localparam logic [31:0] STEP           = C - (32'd1 << 24);  // p2 up by c, q down by 1

    // The lower 16 bits of 60000 and -60000
    localparam logic [15:0] LIMIT     = 16'd60000;
    localparam logic [15:0] NEG_LIMIT = -LIMIT;

    // ---- Passes of 32 cycles ----
    localparam logic [1:0] CHECK = 2'd0;  // is the trim within the limits?
    localparam logic [1:0] FIRST = 2'd1;  // result <= start value + 128 trim
    localparam logic [1:0] ADD   = 2'd2;  // result <= result + STEP
    localparam logic [1:0] TURN  = 2'd3;  // 31 steps to the right are one to the left

    logic        running, last;
    logic [1:0]  pass;
    logic [4:0]  bit_no;
    logic [31:0] result;

    always_comb last = bit_no == 5'd31;

    always_ff @(posedge clk) begin
        if (rst) running <= 1'b0;
        else if (start) begin
            running <= 1'b1;
            pass    <= CHECK;
            bit_no  <= 5'd0;
        end else if (next) begin
            running <= 1'b1;
            pass    <= TURN;
            bit_no  <= 5'd1;
        end else if (running) begin
            bit_no <= bit_no + 5'd1;
            if (last) begin
                case (pass)
                    CHECK:   pass <= FIRST;
                    FIRST:   pass <= ADD;
                    ADD:     running <= result[24];  // the sign of p2, before the last shift
                    default: running <= 1'b0;
                endcase
            end
        end
    end

    // ---- Trim ----
    // Its 17 bits turn round once in bits 7 to 23 of a pass
    logic [16:0] taken;
    logic        negative, above, limit_bit, trim_bit, trim_turns;
    logic [3:0]  trim_no;
    logic        from_7, from_23;  // bit_no is at least that

    always_comb begin
        trim_no    = bit_no[3:0] - 4'd7;
        limit_bit  = negative ? NEG_LIMIT[trim_no] : LIMIT[trim_no];
        from_7     = bit_no[4:3] != 2'd0 || bit_no[2:0] == 3'd7;
        from_23    = bit_no[4] && (bit_no[3] || bit_no[2:0] == 3'd7);
        trim_turns = running && !pass[1] && from_7 && bit_no[4:3] != 2'd3;

        if (!from_7) trim_bit = 1'b0;
        else if (from_23) trim_bit = negative;
        else trim_bit = above != negative ? limit_bit : taken[0];
    end

    always_ff @(posedge clk) begin
        if (start) begin
            taken    <= trim;
            negative <= trim[16];
            above    <= trim[16];  // for a trim equal to the limit
        end else if (trim_turns) begin
            taken <= {taken[0], taken[16:1]};
            // The last bit that differs decides
            if (pass == CHECK && !from_23 && taken[0] != limit_bit) above <= taken[0];
        end
        trim_new <= taken != trim;
    end

    // ---- Adder ----
    logic a, b, carry;

    always_comb begin
        a = pass == FIRST ? trim_bit : result[0];
        case (pass)
            FIRST:   b = rate ? (negative ? START_48K_NEG[bit_no] : START_48K[bit_no])
                              : (negative ? START_44K1_NEG[bit_no] : START_44K1[bit_no]);
            ADD:     b = STEP[bit_no];
            default: b = 1'b0;
        endcase
    end

    always_ff @(posedge clk) begin
        carry <= running && !last && ((a & b) | (a & carry) | (b & carry));
        if (running) result <= {a ^ b ^ carry, result[31:1]};
    end

    always_comb result_bit = result[31];
endmodule

`default_nettype wire
