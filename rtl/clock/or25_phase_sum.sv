// SPDX-License-Identifier: Apache-2.0
// Sum of 128 phase errors for or25_clock_loop, specs/gateware.md section 7.2.
`default_nettype none

module or25_phase_sum (
    input  wire         clk,
    input  wire         rst,
    input  wire         locked,
    input  wire         phase_valid,
    input  wire  [9:0]  phase_err,
    output logic        sum_valid,
    output logic [16:0] sum
);
    logic [16:0] total, next_total;
    logic [6:0]  count;
    logic        last;

    always_comb begin
        next_total = total + {{7{phase_err[9]}}, phase_err};
        last       = phase_valid && count == 7'd127;
    end

    always_ff @(posedge clk) begin
        if (rst || !locked) begin
            total     <= 17'd0;
            count     <= 7'd0;
            sum_valid <= 1'b0;
        end else begin
            sum_valid <= last;
            if (phase_valid) begin
                total <= last ? 17'd0 : next_total;
                count <= count + 7'd1;
            end
        end
        if (rst) sum <= 17'd0;
        else if (locked && last) sum <= next_total;
    end
endmodule

`default_nettype wire
