// SPDX-License-Identifier: Apache-2.0
// One bench for each module of rtl/channels: the module and an or25_player. The order of the
// signals in drive and seen is repeated in the test files. Each output takes whole hexadecimal
// digits, so that a line of the trace can be cut into signals. For simulation only.
`default_nettype none

module or25_frame_buffer_bench;
    logic        clk, rst, byte_valid, frame_end, frame_bmc_ok, frame_parity_ok, lost, bd_valid;
    logic [5:0]  byte_idx, rd_idx;
    logic [7:0]  byte_data, rd_data;
    logic [3:0]  bd;
    logic [9:0]  ui_cnt;
    logic        rd_active, underflow, overflow;
    logic [40:0] drive;

    or25_player #(.IN_BITS(41), .OUT_BITS(20)) player (
        .clk, .drive,
        .seen({rd_data, 3'b0, rd_active, 3'b0, underflow, 3'b0, overflow})
    );
    assign {rst, byte_valid, byte_idx, byte_data, frame_end, frame_bmc_ok, frame_parity_ok, lost,
            bd_valid, bd, ui_cnt, rd_idx} = drive;

    // The second reader asks for the same byte and must get the same answer
    logic [7:0] rd1_data, rd2_data;
    wire  [5:0] rd2_idx = rd_idx;
    assign rd_data = rd1_data === rd2_data ? rd1_data : 'x;
    wire ui_start = ui_cnt == 10'd0;
    or25_frame_buffer dut (.rd_data(rd1_data), .*);
endmodule

// Contains a stand-in for or25_frame_buffer with the same latency. The table writes the next
// frame byte by byte into "next", and shows it with fb_swap. While fb_noise is set, rd_data is
// fb_data, as in the first cycles after a tick, when rd_data may belong to either frame.
module or25_slot_rx_bench;
    logic         clk, rst, bd_valid, run_lsb_first, rd_active, slot_valid;
    logic [9:0]   ui_cnt;
    logic [3:0]   bd;
    logic [63:0]  run_map;
    logic [5:0]   rd_idx;
    logic [7:0]   rd_data;
    logic [2:0]   slot_idx;
    logic [31:0]  slot_word;
    logic         fb_write, fb_swap, fb_noise;
    logic [5:0]   fb_idx;
    logic [7:0]   fb_data;
    logic [98:0]  drive;

    or25_player #(.IN_BITS(99), .OUT_BITS(48)) player (
        .clk, .drive, .seen({2'b0, rd_idx, 3'b0, slot_valid, 1'b0, slot_idx, slot_word})
    );
    assign {rst, ui_cnt, bd_valid, bd, run_map, run_lsb_first, rd_active,
            fb_write, fb_idx, fb_data, fb_swap, fb_noise} = drive;

    logic [479:0] next, shown;
    logic [5:0]   idx;
    always @(posedge clk) begin
        if (fb_write) next[8*fb_idx-8+:8] <= fb_data;
        if (fb_swap) shown <= next;
        idx <= rd_idx;
        if (fb_noise) rd_data <= fb_data;
        else if (!rd_active || idx == 6'd0 || idx > 6'd60) rd_data <= 8'd0;
        else rd_data <= shown[8*idx-8+:8];
    end

    logic [2:0] map_slot;
    logic [7:0] map_entry;
    always @(posedge clk) map_entry <= run_map[{map_slot, 3'd0} +: 8];

    or25_slot_rx dut (
        .clk, .rst, .ui_start(ui_cnt == 10'd0), .bd_valid, .bd, .map_slot, .map_entry,
        .run_lsb_first,
        .rd_idx, .rd_data, .rd_active, .slot_valid, .slot_idx, .slot_word
    );
endmodule

// loop = 0: i2s_sdin comes from the table. Otherwise it is i2s_sdout after loop - 1 registers.
module or25_i2s_bench;
    logic        clk, rst, cfg_tdm, cfg_mclk_512, slot_valid, cap_valid;
    logic [9:0]  ui_cnt;
    logic [2:0]  slot_idx, cap_idx;
    logic [31:0] slot_word, cap_word;
    logic        i2s_mclk, i2s_bclk, i2s_lrclk, i2s_sdout, i2s_sdin;
    logic        sdin;
    logic [1:0]  loop;
    logic [51:0] drive;

    or25_player #(.IN_BITS(52), .OUT_BITS(56)) player (
        .clk, .drive,
        .seen({3'b0, i2s_mclk, 3'b0, i2s_bclk, 3'b0, i2s_lrclk, 3'b0, i2s_sdout,
               3'b0, cap_valid, 1'b0, cap_idx, cap_word})
    );
    assign {rst, ui_cnt, cfg_tdm, cfg_mclk_512, slot_valid, slot_idx, slot_word, sdin, loop} = drive;

    logic [1:0] sent;
    always @(posedge clk) sent <= {sent[0], i2s_sdout};
    always_comb begin
        case (loop)
            2'd0:    i2s_sdin = sdin;
            2'd1:    i2s_sdin = i2s_sdout;
            2'd2:    i2s_sdin = sent[0];
            default: i2s_sdin = sent[1];
        endcase
    end

    or25_i2s dut (
        .clk, .rst, .ui_cnt, .ui_start(ui_cnt == 10'd0), .cfg_tdm, .cfg_mclk_512,
        .slot_valid, .slot_idx, .slot_word,
        .cap_valid, .cap_idx, .cap_word, .i2s_mclk, .i2s_bclk, .i2s_lrclk, .i2s_sdout, .i2s_sdin
    );
endmodule

module or25_slot_tx_bench;
    logic         clk, rst, run_en, bd_valid, run_lsb_first, cap_valid, ins_req;
    logic [9:0]   ui_cnt;
    logic [3:0]   bd;
    logic [63:0]  run_map;
    logic [2:0]   cap_idx;
    logic [31:0]  cap_word;
    logic [5:0]   ins_idx;
    logic [7:0]   ins_mask, ins_data;
    logic [124:0] drive;

    or25_player #(.IN_BITS(125), .OUT_BITS(16)) player (.clk, .drive, .seen({ins_mask, ins_data}));
    assign {rst, ui_cnt, run_en, bd_valid, bd, run_map, run_lsb_first,
            cap_valid, cap_idx, cap_word, ins_req, ins_idx} = drive;

    logic [2:0] map_slot;
    logic [7:0] map_entry;
    always @(posedge clk) map_entry <= run_map[{map_slot, 3'd0} +: 8];

    or25_slot_tx dut (
        .clk, .rst, .ui_cnt, .ui_start(ui_cnt == 10'd0), .run_en, .bd_valid, .bd,
        .map_slot, .map_entry, .run_lsb_first,
        .cap_valid, .cap_idx, .cap_word, .ins_req, .ins_idx, .ins_mask, .ins_data
    );
endmodule

module or25_record_fifo_bench #(
    parameter ADDR_BITS = 4,
    parameter USE_SPRAM = 0
);
    logic               clk, rst, wr_valid, wr_commit, wr_abort, rd_ready, dropped, rd_valid;
    logic [31:0]        wr_data, wr_header, rd_data;
    logic [ADDR_BITS:0] level, total;
    logic [68:0]        drive;

    or25_player #(.IN_BITS(69), .OUT_BITS(56)) player (
        .clk, .drive,
        .seen({3'b0, dropped, 3'b0, rd_valid, {(15 - ADDR_BITS){1'b0}}, level, rd_data})
    );
    assign {rst, wr_valid, wr_data, wr_commit, wr_header, wr_abort, rd_ready} = drive;
    or25_record_fifo #(.ADDR_BITS(ADDR_BITS), .USE_SPRAM(USE_SPRAM)) dut (.*);
endmodule

module or25_record_fifo_8_bench;
    or25_record_fifo_bench #(.ADDR_BITS(8)) bench ();
endmodule

module or25_record_fifo_spram_bench;
    or25_record_fifo_bench #(.ADDR_BITS(14), .USE_SPRAM(1)) bench ();
endmodule

// The cell alone, driven by cocotb directly
module or25_spram_bench;
    logic [13:0] ADDRESS;
    logic [15:0] DATAIN, DATAOUT;
    logic [3:0]  MASKWREN;
    logic        WREN, CHIPSELECT, CLOCK, STANDBY, SLEEP, POWEROFF;

    SB_SPRAM256KA cell_under_test (.*);
endmodule

module or25_block_recorder_bench;
    logic        clk, rst, run_en, wr_valid, blk_valid, blk_crc_ok;
    logic [4:0]  wr_idx;
    logic [7:0]  wr_data;
    logic [15:0] blk_err_mask;
    logic        rec_valid, rec_commit, rec_abort;
    logic [31:0] rec_data, rec_header;
    logic [33:0] drive;

    or25_player #(.IN_BITS(34), .OUT_BITS(76)) player (
        .clk, .drive,
        .seen({3'b0, rec_valid, 3'b0, rec_commit, 3'b0, rec_abort, rec_data, rec_header})
    );
    assign {rst, run_en, wr_valid, wr_idx, wr_data, blk_valid, blk_err_mask, blk_crc_ok} = drive;
    or25_block_recorder dut (.*);
endmodule

module or25_capture_bench;
    logic        clk, rst, run_streaming, run_packet, run_control, lost;
    logic        byte_valid, frame_end, frame_bmc_ok, frame_parity_ok;
    logic [5:0]  byte_idx;
    logic [7:0]  byte_data;
    logic [1:0]  frame_pre;
    logic [3:0]  frame_bd;
    logic        rec_valid, rec_commit, rec_abort;
    logic [31:0] rec_data, rec_header;
    logic [28:0] drive;

    or25_player #(.IN_BITS(29), .OUT_BITS(76)) player (
        .clk, .drive,
        .seen({3'b0, rec_valid, 3'b0, rec_commit, 3'b0, rec_abort, rec_data, rec_header})
    );
    assign {rst, run_streaming, run_packet, run_control, byte_valid, byte_idx, byte_data,
            frame_end, frame_pre, frame_bmc_ok, frame_parity_ok, frame_bd, lost} = drive;
    or25_capture dut (.*);
endmodule

// Driven by cocotb directly, because it has two clocks
module or25_async_fifo_bench (
    input  wire         wr_clk,
    input  wire         wr_rst,
    input  wire         wr_valid,
    input  wire  [11:0] wr_data,
    output logic        wr_ready,
    input  wire         rd_clk,
    input  wire         rd_rst,
    output logic        rd_valid,
    output logic [11:0] rd_data,
    input  wire         rd_ready
);
    or25_async_fifo #(.WIDTH(12), .ADDR_BITS(3)) dut (.*);
endmodule

`default_nettype wire
