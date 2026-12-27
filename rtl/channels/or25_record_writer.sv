// SPDX-License-Identifier: Apache-2.0
// Write side of a FIFO for whole records, specs/gateware.md section 5.5: where each word goes and
// which records are thrown away. The memory and the read side belong to the module around it.
`default_nettype none

module or25_record_writer #(
    parameter int ADDR_BITS = 9
) (
    input  wire                  clk,
    input  wire                  rst,
    input  wire                  wr_valid,
    input  wire  [31:0]          wr_data,
    input  wire                  wr_commit,
    input  wire  [31:0]          wr_header,
    input  wire                  wr_abort,
    output logic                 dropped,
    input  wire  [ADDR_BITS:0]   rd_ptr,   // words taken since the reset
    output wire  [ADDR_BITS:0]   total,    // words of complete records since the reset
    output logic                 write,
    output logic [ADDR_BITS-1:0] wr_addr,
    output logic [31:0]          wr_word
);
    localparam logic [ADDR_BITS:0] ONE = 1;

    // One bit more than the address, to tell full from empty
    logic [ADDR_BITS:0] start;    // header of the current record
    logic [ADDR_BITS:0] wr_ptr;   // next word of its body
    logic [ADDR_BITS:0] used;     // words up to wr_ptr. The top bit means full.
    logic               too_big;  // a word of the current record did not fit
    logic               fits;     // up to date long before the next word

    assign total = start;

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
endmodule

`default_nettype wire
