// SPDX-License-Identifier: Apache-2.0
// Decides what the transmitter does, specs/gateware.md section 8.1.
`default_nettype none

module or25_node_ctl #(
    parameter int ALLOW_TX = 0
) (
    input  wire        clk,
    input  wire        rst,
    input  wire  [1:0] run_role,
    input  wire        run_wake,
    input  wire        light,
    input  wire        settled,
    input  wire        loop_ready,
    input  wire  [9:0] ui_cnt,
    output logic [1:0] tx_mode,
    output logic       forward_en,
    output logic       master_en
);
    localparam logic [1:0] ROLE_BYPASS = 2'd1;
    localparam logic [1:0] ROLE_SLAVE  = 2'd2;
    localparam logic [1:0] ROLE_MASTER = 2'd3;

    // ---- Light ----
    // change_cnt counts frame starts since light was last equal to lit. The first of them ends
    // a part of a frame only, so n whole frames have passed when it is n and the next one comes.
    logic       frame_start, lit;
    logic [4:0] change_cnt;

    always_comb frame_start = ui_cnt == 10'd0;

    always_ff @(posedge clk) begin
        if (rst) begin
            lit        <= 1'b0;
            change_cnt <= 5'd0;
        end else if (light == lit) begin
            change_cnt <= 5'd0;
        end else if (frame_start) begin
            change_cnt <= change_cnt + 5'd1;
            if (change_cnt == (lit ? 5'd16 : 5'd2)) lit <= light;
        end
    end

    // ---- Source of the frames ----
    // An enable without frames means that the next frame start is waited for
    logic forward, master, next_forward, next_master;
    logic bypass, frames;  // tx_mode is 1 or 2
    logic from_master;     // source of the frames that are being sent

    always_comb begin
        next_master  = run_role == ROLE_MASTER;
        next_forward = run_role == ROLE_SLAVE &&
                       (run_wake || (lit && (forward || (bypass && settled && loop_ready))));
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            forward <= 1'b0;
            master  <= 1'b0;
        end else begin
            forward <= next_forward;
            master  <= next_master;
        end
    end

    // ---- Transmitter ----
    // Dark from power-up. Verilator rejects always_ff together with an initial value.
    initial begin
        bypass = 1'b0;
        frames = 1'b0;
    end
    always @(posedge clk) begin
        if (rst) begin
            bypass <= 1'b0;
            frames <= 1'b0;
        end else begin
            // From one source to the other it is dark until the next frame starts
            if (frames) frames <= from_master ? next_master : next_forward;
            else frames <= frame_start && ((forward && next_forward) || (master && next_master));

            bypass <= lit && !frames && (run_role == ROLE_BYPASS || run_role == ROLE_SLAVE) &&
                      (!forward || (bypass && !frame_start));
        end
    end

    always_ff @(posedge clk) begin
        if (!frames) from_master <= master;
    end

    always_comb begin
        tx_mode    = {2{ALLOW_TX != 0}} & {frames, bypass};
        forward_en = ALLOW_TX != 0 && forward;
        master_en  = ALLOW_TX != 0 && master;
    end
endmodule

`default_nettype wire
