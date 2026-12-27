// SPDX-License-Identifier: Apache-2.0
// FIFO for records of 32-bit words, specs/gateware.md section 5.5.
// The place for the header is left free until the end of the record. Only then does the record
// become visible to the read side.
`default_nettype none

module or25_record_fifo #(
    parameter int ADDR_BITS = 9,  // at least 2
    parameter int USE_SPRAM = 0  // 1: two SB_SPRAM256KA, only with ADDR_BITS = 14
) (
    input  wire                clk,
    input  wire                rst,
    input  wire                wr_valid,
    input  wire  [31:0]        wr_data,
    input  wire                wr_commit,
    input  wire  [31:0]        wr_header,
    input  wire                wr_abort,
    output logic               dropped,
    output logic               rd_valid,
    output logic [31:0]        rd_data,
    input  wire                rd_ready,
    output logic [ADDR_BITS:0] level
);
    localparam logic [ADDR_BITS:0] ONE = 1;

    // One bit more than the address, to tell full from empty
    logic [ADDR_BITS:0]   start;    // header of the current record
    logic [ADDR_BITS:0]   wr_ptr;   // next word of its body
    logic [ADDR_BITS:0]   rd_ptr;
    logic [ADDR_BITS:0]   used;     // words up to wr_ptr. The top bit means full.
    logic                 too_big;  // a word of the current record did not fit
    logic                 fits;     // up to date long before the next word
    logic                 write, take;
    logic [ADDR_BITS-1:0] wr_addr;
    logic [31:0]          wr_word, rd_q;

    // ---- Write side ----
    always_comb begin
        write   = (wr_valid || wr_commit) && fits;
        wr_addr = wr_commit ? start[ADDR_BITS-1:0] : wr_ptr[ADDR_BITS-1:0];
        wr_word = wr_commit ? wr_header : wr_data;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            start   <= '0;
            wr_ptr  <= ONE;
            used    <= '0;
            fits    <= 1'b1;
            too_big <= 1'b0;
            dropped <= 1'b0;
        end else begin
            used    <= wr_ptr - rd_ptr;
            fits    <= !too_big && !used[ADDR_BITS];
            dropped <= wr_commit && !fits;
            if (wr_commit || wr_abort) too_big <= 1'b0;
            else if (wr_valid && !fits) too_big <= 1'b1;
            if (wr_commit && fits) start <= wr_ptr;
            if (wr_abort || (wr_commit && !fits)) wr_ptr <= start + ONE;
            else if (write) wr_ptr <= wr_ptr + ONE;
        end
    end

    // ---- Read side ----
    // The memory is read all the time. rd_q is good if the last cycle read the word at rd_ptr,
    // and level then counts that word too.
    logic       q_good;
    logic [1:0] not_empty;  // level is not 0, in two parts to have shorter paths

    always_comb take = rd_valid && rd_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            rd_ptr    <= '0;
            level     <= '0;
            not_empty <= 2'd0;
            q_good    <= 1'b0;
            rd_valid  <= 1'b0;
            rd_data   <= 32'd0;
        end else begin
            level     <= start - rd_ptr;
            not_empty <= {start[ADDR_BITS:ADDR_BITS/2] != rd_ptr[ADDR_BITS:ADDR_BITS/2],
                          start[ADDR_BITS/2-1:0] != rd_ptr[ADDR_BITS/2-1:0]};
            q_good    <= !take && !(USE_SPRAM != 0 && write);
            if (take) begin
                rd_ptr   <= rd_ptr + ONE;
                rd_valid <= 1'b0;
            end else if (!rd_valid && q_good && not_empty != 2'd0) begin
                rd_valid <= 1'b1;
                rd_data  <= rd_q;
            end
        end
    end

    // ---- Memory ----
    generate
        if (USE_SPRAM != 0) begin : g_spram
            // One port only: a write takes the place of a read
            logic [ADDR_BITS-1:0] addr;
            always_comb addr = write ? wr_addr : rd_ptr[ADDR_BITS-1:0];

            SB_SPRAM256KA high (
                .ADDRESS(addr), .DATAIN(wr_word[31:16]), .MASKWREN(4'b1111), .WREN(write),
                .CHIPSELECT(1'b1), .CLOCK(clk), .STANDBY(1'b0), .SLEEP(1'b0), .POWEROFF(1'b1),
                .DATAOUT(rd_q[31:16])
            );
            SB_SPRAM256KA low (
                .ADDRESS(addr), .DATAIN(wr_word[15:0]), .MASKWREN(4'b1111), .WREN(write),
                .CHIPSELECT(1'b1), .CLOCK(clk), .STANDBY(1'b0), .SLEEP(1'b0), .POWEROFF(1'b1),
                .DATAOUT(rd_q[15:0])
            );
        end else begin : g_bram
            (* ram_style = "block" *) logic [31:0] mem [0:2**ADDR_BITS-1];
            always_ff @(posedge clk) begin
                if (write) mem[wr_addr] <= wr_word;
                rd_q <= mem[rd_ptr[ADDR_BITS-1:0]];
                // Never used. Saying so saves the logic for a defined result in the block RAM.
                if (write && wr_addr == rd_ptr[ADDR_BITS-1:0]) rd_q <= 'x;
            end
        end
    endgenerate
endmodule

`default_nettype wire
