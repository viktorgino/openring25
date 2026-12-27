// SPDX-License-Identifier: Apache-2.0
// Behavioural stand-in for the iCE40 primitive, for lint and simulation only. It handles one
// use: port A = 4 x reference, port B = port A / 2, rising edges aligned. The output period
// follows the measured reference period. LOCK rises after 16 reference periods and falls when
// the reference stops. Needs a time unit of 1 ns, which sim/cocotb/or25_sim.py sets.

module SB_PLL40_2F_CORE #(
    parameter FEEDBACK_PATH = "SIMPLE",
    parameter PLLOUT_SELECT_PORTA = "GENCLK",
    parameter PLLOUT_SELECT_PORTB = "GENCLK",
    parameter logic [3:0] DIVR = 4'd0,
    parameter logic [6:0] DIVF = 7'd0,
    parameter logic [2:0] DIVQ = 3'd0,
    parameter logic [2:0] FILTER_RANGE = 3'd0
) (
    input wire REFERENCECLK,
    output wire PLLOUTCOREA,
    output wire PLLOUTGLOBALA,
    output wire PLLOUTCOREB,
    output wire PLLOUTGLOBALB,
    input wire EXTFEEDBACK,
    input wire [7:0] DYNAMICDELAY,
    output wire LOCK,
    input wire BYPASS,
    input wire RESETB,
    input wire LATCHINPUTVALUE,
    output wire SDO,
    input wire SDI,
    input wire SCLK
);
    logic clk_a = 1'b0;
    logic clk_b = 1'b0;
    logic locked = 1'b0;

`ifndef VERILATOR
    realtime last_edge = 0.0;
    realtime period = 0.0;
    integer good = 0;

    initial begin
        if (FEEDBACK_PATH != "SIMPLE" || PLLOUT_SELECT_PORTA != "GENCLK" ||
            PLLOUT_SELECT_PORTB != "GENCLK_HALF" || DIVR != 4'd0 || DIVF != 7'd31 ||
            DIVQ != 3'd3 || FILTER_RANGE != 3'd2)
            $fatal(1, "SB_PLL40_2F_CORE: settings not modelled");
    end

    always @(posedge REFERENCECLK) begin
        period = $realtime - last_edge;
        last_edge = $realtime;
        if (good < 16) good = good + 1;
        else locked = RESETB;
    end

    // Four fast periods per reference period, so eight half periods
    always begin : generate_clocks
        integer i;
        @(posedge REFERENCECLK);
        if (locked) begin
            for (i = 0; i < 8; i = i + 1) begin
                clk_a = ~i[0];
                if (!i[0]) clk_b = ~i[1];
                if (i < 7) #(period / 8.0);
            end
        end
    end

    always begin : watch_reference
        #1000;
        if ($realtime - last_edge > 1000.0) begin
            locked = 1'b0;
            good = 0;
        end
    end
`endif

    assign PLLOUTCOREA = clk_a;
    assign PLLOUTGLOBALA = clk_a;
    assign PLLOUTCOREB = clk_b;
    assign PLLOUTGLOBALB = clk_b;
    assign LOCK = locked;
    assign SDO = 1'b0;

    wire unused = &{1'b0, EXTFEEDBACK, DYNAMICDELAY, BYPASS, LATCHINPUTVALUE, SDI, SCLK
`ifdef VERILATOR
        , REFERENCECLK, RESETB, DIVR, DIVF, DIVQ, FILTER_RANGE
`endif
    };
endmodule
