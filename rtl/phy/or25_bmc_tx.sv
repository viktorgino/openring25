// SPDX-License-Identifier: Apache-2.0
// Line encoder, specs/gateware.md section 2.3.
`default_nettype none

module or25_bmc_tx (
    input  wire        clk,
    input  wire        rst,
    input  wire        sym_valid,
    input  wire        sym_raw,
    input  wire        sym_first,
    input  wire  [1:0] sym,
    output logic       tx_ui
);
    // tx_ui doubles as "last UI sent": after a gap it is 0, as the next symbol needs it
    logic second, second_valid, inverted, invert;

    always_comb invert = sym_first ? tx_ui : inverted;

    always_ff @(posedge clk) begin
        if (rst) begin
            tx_ui        <= 1'b0;
            second       <= 1'b0;
            second_valid <= 1'b0;
            inverted     <= 1'b0;
        end else begin
            second_valid <= sym_valid;
            if (sym_valid) begin
                tx_ui    <= sym_raw ? sym[1] ^ invert : !tx_ui;
                second   <= sym_raw ? sym[0] ^ invert : !tx_ui ^ sym[0];
                inverted <= invert;
            end else begin
                tx_ui <= second_valid && second;
            end
        end
    end
endmodule

`default_nettype wire
