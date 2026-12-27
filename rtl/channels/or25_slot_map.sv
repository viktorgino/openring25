// SPDX-License-Identifier: Apache-2.0
// Slot settings between the host and the audio modules, specs/gateware.md section 5.8.
// Two block RAMs are the crossing from clk_host to clk_sys.
`default_nettype none

module or25_slot_map (
    // Host side
    input  wire         wr_clk,
    input  wire         wr,
    input  wire  [1:0]  wr_addr,  // {TX_MAP, HIGH}
    input  wire  [31:0] wr_data,
    // Ring side
    input  wire         clk,
    input  wire  [2:0]  rx_slot,
    output wire  [7:0]  rx_entry,
    input  wire  [2:0]  tx_slot,
    output wire  [7:0]  tx_entry
);
    (* ram_style = "block" *) logic [31:0] rx_words [0:1];
    (* ram_style = "block" *) logic [31:0] tx_words [0:1];
    logic [31:0] rx_word, tx_word;
    logic [1:0]  rx_low, tx_low;

    initial for (int i = 0; i < 2; i = i + 1) begin
        rx_words[i] = 32'd0;
        tx_words[i] = 32'd0;
    end

    always @(posedge wr_clk) begin  // always_ff allows no initial value
        if (wr && !wr_addr[1]) rx_words[wr_addr[0]] <= wr_data;
        if (wr && wr_addr[1]) tx_words[wr_addr[0]] <= wr_data;
    end

    always_ff @(posedge clk) begin
        rx_word <= rx_words[rx_slot[2]];
        tx_word <= tx_words[tx_slot[2]];
        rx_low  <= rx_slot[1:0];
        tx_low  <= tx_slot[1:0];
    end

    assign rx_entry = rx_word[{rx_low, 3'd0} +: 8];
    assign tx_entry = tx_word[{tx_low, 3'd0} +: 8];
endmodule

`default_nettype wire
