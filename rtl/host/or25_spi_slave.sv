// SPDX-License-Identifier: Apache-2.0
// SPI port of the host, specs/gateware.md section 6.1 and specs/host_interface.md section 2.
//
// Only one byte at a time crosses between spi_sck and clk, so the word is stored just once.
// Every value that crosses, with T for one period of clk (at most 52.1 ns), and 320 ns for a
// byte at 25 MHz:
//   spi_cs_n            Sets the register deselected at once, and the next edge of clk clears it.
//                       Two more registers follow. It also is the asynchronous reset on the
//                       spi_sck side, released at least 100 ns before the first edge of spi_sck.
//   byte_flip,          Registers that flip at the last bit of a byte and at the first bit of
//   word_flip           a data word, then two registers. No reset, so an event that comes just
//                       before spi_cs_n goes high is kept. That is at least 40 ns earlier, so
//                       clk never sees the end before the event, only together with it.
//   rx_byte             Changes with byte_flip and is used 2 T to 3 T later. The next change
//                       comes after 320 ns.
//   data[31:24],        Used by spi_sck at the last bit of a byte. They change at most 5 T
//   tx_on               (261 ns) after the last bit of the byte before, and at least 2 T after.
`default_nettype none

(* keep_hierarchy *)  // specs/gateware.md section 3.4
module or25_spi_slave (
    input  wire         clk,
    input  wire         rst,
    input  wire         spi_cs_n,
    input  wire         spi_sck,
    input  wire         spi_mosi,
    output logic        spi_miso,
    output wire         spi_miso_oe,
    output logic        bus_rd,
    output logic        bus_wr,
    output logic [7:0]  bus_addr,
    output wire  [31:0] bus_wdata,
    input  wire  [31:0] bus_rdata,
    output logic        bus_taken
);
    logic [31:0] data;   // word that is being sent or received, next byte to send on top
    logic        tx_on;  // data belongs on spi_miso

    // ---- Shift register, on spi_sck ----
    logic [4:0] bit_no;
    logic       after_header;  // the first 32 bits are over
    logic [7:0] shift;         // sends from the top and receives at the bottom
    logic [7:0] rx_byte;
    logic       byte_flip, word_flip;
    logic       last_bit;

    always_comb last_bit = bit_no[2:0] == 3'd7;

    always_ff @(posedge spi_sck or posedge spi_cs_n) begin
        if (spi_cs_n) begin
            bit_no       <= 5'd0;
            after_header <= 1'b0;
            shift        <= 8'd0;
        end else begin
            bit_no <= bit_no + 5'd1;
            if (bit_no == 5'd31) after_header <= 1'b1;
            if (last_bit) shift <= data[31:24] & {8{tx_on}};
            else shift <= {shift[6:0], spi_mosi};
        end
    end

    always_ff @(posedge spi_sck) begin
        if (last_bit) rx_byte <= {shift[6:0], spi_mosi};
    end

    initial begin
        byte_flip = 1'b0;
        word_flip = 1'b0;
    end
    always @(posedge spi_sck) begin  // always_ff allows no initial value
        if (last_bit) byte_flip <= !byte_flip;
        if (after_header && bit_no == 5'd0) word_flip <= !word_flip;
    end

    always_ff @(negedge spi_sck or posedge spi_cs_n) begin
        if (spi_cs_n) spi_miso <= 1'b0;
        else spi_miso <= shift[7];
    end

    assign spi_miso_oe = !spi_cs_n;

    // ---- Events, on clk ----
    logic deselected, idle, byte_now, byte_seen, word_now, word_seen;
    logic byte_done, word_begins;

    always_ff @(posedge clk or posedge spi_cs_n) begin
        if (spi_cs_n) deselected <= 1'b1;
        else deselected <= 1'b0;
    end

    or25_sync_bits #(.WIDTH(3)) sync (
        .clk, .d({deselected, byte_flip, word_flip}), .q({idle, byte_now, word_now})
    );

    always_comb begin
        byte_done   = byte_now != byte_seen;
        word_begins = word_now != word_seen;
    end

    // ---- Commands ----
    logic       ignore;       // until the end of the transfer
    logic       in_header;    // command and register number
    logic [1:0] byte_no;
    logic       is_write, same_reg;
    logic       rdata_valid;  // bus_rdata is the answer to bus_rd

    assign bus_wdata = data;

    always_ff @(posedge clk) begin
        byte_seen <= byte_now;
        word_seen <= word_now;

        if (rst) data <= 32'd0;
        else if (rdata_valid) data <= bus_rdata;
        else if (byte_done && (is_write || tx_on)) data <= {data[23:0], rx_byte};

        if (rst) begin
            bus_addr <= 8'd0;
        end else if (byte_done && in_header) begin
            if (byte_no[0]) bus_addr <= rx_byte;
            else {is_write, same_reg} <= rx_byte[7:6];
        end else if ((bus_wr || bus_taken) && !same_reg) begin
            bus_addr <= bus_addr + 8'd1;
        end

        if (rst) begin
            bus_rd      <= 1'b0;
            bus_wr      <= 1'b0;
            bus_taken   <= 1'b0;
            rdata_valid <= 1'b0;
            ignore      <= 1'b1;
            in_header   <= 1'b1;
            byte_no     <= 2'd0;
            tx_on       <= 1'b0;
        end else begin
            bus_rd      <= 1'b0;
            bus_wr      <= 1'b0;
            bus_taken   <= word_begins && !ignore && !is_write;
            rdata_valid <= bus_rd;
            if (byte_done && !ignore) begin
                byte_no <= byte_no + 2'd1;
                if (in_header) begin
                    if (!byte_no[0]) ignore <= rx_byte[5:0] != 6'd0;
                    else begin
                        in_header <= 1'b0;
                        bus_rd    <= !is_write;
                    end
                end else if (is_write) begin
                    bus_wr <= byte_no == 2'd1;
                end else if (byte_no == 2'd2) begin
                    // The last byte before a data word begins, and data is free again: the
                    // byte before it was copied to shift at the event that is handled here
                    tx_on  <= 1'b1;
                    bus_rd <= tx_on;
                end
            end
            if (idle) begin
                ignore    <= 1'b0;
                in_header <= 1'b1;
                byte_no   <= 2'd0;
                tx_on     <= 1'b0;
            end
        end
    end
endmodule

`default_nettype wire
