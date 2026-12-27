// SPDX-License-Identifier: Apache-2.0
// Frame generator, specs/gateware.md section 2.4.
// All control signals are decoded from the frame counter and not from a state of their own, so
// a jump of the counter does no harm beyond the frame in progress.
`default_nettype none

module or25_tx_frame (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    input  wire  [9:0] ui_cnt,
    input  wire  [7:0] cfg_pre_block,
    input  wire  [7:0] cfg_pre_frame,
    input  wire  [7:0] cfg_pre_alt,
    input  wire        cfg_msb_first,
    input  wire        cfg_parity_bd,
    input  wire  [1:0] pre_type,
    input  wire  [3:0] bd,
    input  wire  [6:0] status,
    output logic       byte_req,
    output logic [5:0] byte_idx,
    input  wire  [7:0] byte_data,
    output logic       tx_ui
);
    // ---- Stage 1: decoded position and the settings of the frame ----
    // Fields are kept in the order on the wire, first bit on top
    logic       active;
    logic [7:0] wave;
    logic [3:0] bd_wire;
    logic [6:0] status_wire;
    logic       half;                   // second UI of a symbol
    logic [1:0] pair;                   // symbol of the preamble
    logic       in_pre, in_bd, in_parity;
    logic       load_byte, load_status;
    logic       frame_start;

    always_comb frame_start = ui_cnt == 10'd0;

    always_ff @(posedge clk) begin
        half        <= ui_cnt[0];
        pair        <= ui_cnt[2:1];
        in_pre      <= ui_cnt[9:3] == 7'd0;
        in_bd       <= ui_cnt[9:3] == 7'd1;
        in_parity   <= ui_cnt[9:1] == 9'd511;
        load_byte   <= ui_cnt[3:0] == 4'd15;
        load_status <= ui_cnt[9:4] == 6'd62;
        if (frame_start) begin
            wave <= pre_type == or25_pkg::PRE_BLOCK ? cfg_pre_block :
                    pre_type == or25_pkg::PRE_ALT   ? cfg_pre_alt : cfg_pre_frame;
            bd_wire     <= cfg_msb_first ? bd : {bd[0], bd[1], bd[2], bd[3]};
            status_wire <= cfg_msb_first ? status : {status[0], status[1], status[2], status[3],
                                                     status[4], status[5], status[6]};
        end
        if (rst) active <= 1'b0;
        else if (frame_start) active <= en;
    end

    // Ask as late as possible: the byte is there just before its first bit is sent
    always_ff @(posedge clk) begin
        if (!rst && active && ui_cnt[3:0] == 4'd14 && ui_cnt[9:4] < 6'd62) begin
            byte_req <= 1'b1;
            byte_idx <= ui_cnt[9:4] + 6'd1;
        end else begin
            byte_req <= 1'b0;
            byte_idx <= 6'd0;
        end
    end

    // ---- Stage 2: shift register, parity and symbols ----
    logic [7:0] shift, byte_wire;
    logic       parity, data_bit;
    logic       sym_valid, sym_raw, sym_first, dark;
    logic [1:0] sym;

    always_comb begin
        byte_wire = cfg_msb_first ? byte_data : {byte_data[0], byte_data[1], byte_data[2],
                                                 byte_data[3], byte_data[4], byte_data[5],
                                                 byte_data[6], byte_data[7]};
        data_bit = in_parity ? parity : shift[7];
    end

    always_ff @(posedge clk) begin
        if (in_pre) shift <= {bd_wire, 4'd0};
        else if (load_byte) shift <= load_status ? {status_wire, 1'b0} : byte_wire;
        else if (half) shift <= {shift[6:0], 1'b0};

        if (in_pre) parity <= 1'b0;
        else if (!half && (cfg_parity_bd || !in_bd)) parity <= parity ^ shift[7];

        sym_raw   <= in_pre;
        sym_first <= in_pre && pair == 2'd0;
        if (in_pre) begin
            case (pair)
                2'd0:    sym <= wave[7:6];
                2'd1:    sym <= wave[5:4];
                2'd2:    sym <= wave[3:2];
                default: sym <= wave[1:0];
            endcase
        end else begin
            sym <= {1'b0, data_bit};
        end
        sym_valid <= !rst && active && !half;
        dark      <= !active;
    end

    // Without this reset, a symbol cut off by a jump would light the first UI of a dark frame
    or25_bmc_tx bmc_tx (
        .clk, .rst(rst || dark), .sym_valid, .sym_raw, .sym_first, .sym, .tx_ui
    );
endmodule

`default_nettype wire
