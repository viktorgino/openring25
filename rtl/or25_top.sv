// SPDX-License-Identifier: Apache-2.0
// Top level for iCESugar with the PHY add-on, specs/gateware.md section 3. Port names and pins:
// hw/pins.pcf.
//
// Two clock domains: clk_host comes from the oscillator in the FPGA and always runs. clk_sys and
// clk_fast come from the PLL, which needs the Si5351A that clk_host sets up. Signals that belong
// to clk_host have names with h_, all others belong to clk_sys. All crossings are in one place.
`default_nettype none

module or25_top #(
    parameter int ALLOW_TX = 0  // 1: the transmitter exists. See specs/SOURCES.md, rule 4.
) (
    // PHY add-on
    inout  wire fot_rx,  // only read: the port of the I/O cell is an inout
    input  wire fot_rx_status,
    output wire fot_tx,
    output wire rx_test,
    input  wire clk_ref,
    inout  wire i2c_scl,
    inout  wire i2c_sda,
    // Host SPI
    input  wire hspi_cs_n,
    input  wire hspi_sck,
    input  wire hspi_mosi,
    inout  wire hspi_miso,
    output wire hspi_irq_n,
    // I2S
    output wire i2s_lrclk,
    output wire i2s_sdout,
    input  wire i2s_sdin,
    output wire i2s_bclk,
    output wire i2s_mclk,
    // On the FPGA board
    output wire led_red_n,
    output wire led_green_n,
    output wire uart_tx,
    input  wire uart_rx
);
    // ---- Clocks and resets ----
    wire clk_host, clk_fast, clk_sys, pll_lock;
    or25_clk clocks (
        .clk_ref, .clk_fast, .clk_sys, .pll_lock
    );
    SB_HFOSC #(
        .CLKHF_DIV("0b01")  // 24 MHz, 19.2 to 28.8 MHz over temperature
    ) oscillator (
        .CLKHFPU(1'b1),
        .CLKHFEN(1'b1),
        .CLKHF(clk_host)
    );

    // The first cycles after configuration
    logic [7:0] h_start;
    logic       h_rst;
    initial h_start = 8'd0;
    always @(posedge clk_host) if (h_rst) h_start <= h_start + 8'd1;  // no always_ff with initial
    always_comb h_rst = !h_start[7];

    // The ring side is in reset without a PLL lock and while the host has not set run. The reset
    // starts at once, because clk_sys may have stopped, and ends in step with clk_sys.
    // It lasts at least 16 cycles, so that the clk_host side of the crossings, which starts its own
    // reset up to 3 cycles of clk_host later, is in reset at the same time.
    logic [1:0] awake;    // pll_lock and run, in step with clk_sys
    logic [3:0] rst_cnt;
    logic       ring_on;  // the opposite of rst, for the clk_host side
    logic       rst;
    wire        h_run;
    wire        alive = pll_lock && h_run;
    initial begin  // as in the FPGA. Without an edge of alive, a simulation would not know.
        awake   = 2'b00;
        rst_cnt = 4'd0;
        ring_on = 1'b0;
    end
    always @(posedge clk_sys or negedge alive) begin
        if (!alive) begin
            awake   <= 2'b00;
            rst_cnt <= 4'd0;
            ring_on <= 1'b0;
        end else begin
            awake <= {awake[0], 1'b1};
            if (awake[1] && rst_cnt != 4'd15) rst_cnt <= rst_cnt + 4'd1;
            ring_on <= rst_cnt == 4'd15;
        end
    end
    always_ff @(posedge clk_sys or negedge alive) begin
        if (!alive) rst <= 1'b1;
        else rst <= rst_cnt != 4'd15;
    end

    // ---- Host port, on clk_host ----
    wire        spi_miso, spi_miso_oe;
    wire        h_bus_rd, h_bus_wr, h_bus_taken;
    wire [7:0]  h_bus_addr;
    wire [31:0] h_bus_wdata, h_bus_rdata;
    or25_spi_slave spi_slave (
        .clk(clk_host), .rst(h_rst),
        .spi_cs_n(hspi_cs_n), .spi_sck(hspi_sck), .spi_mosi(hspi_mosi), .spi_miso, .spi_miso_oe,
        .bus_rd(h_bus_rd), .bus_wr(h_bus_wr), .bus_addr(h_bus_addr), .bus_wdata(h_bus_wdata),
        .bus_rdata(h_bus_rdata), .bus_taken(h_bus_taken)
    );

    // Settings. The cfg_ ones cannot change while the ring side runs, so they need no crossing.
    wire [1:0]  h_role;
    wire        h_wake, h_streaming, h_packet, h_control, h_blocks;
    wire [3:0]  h_master_bd;
    wire        h_test_pattern;
    wire        h_rx_lsb_first, h_tx_lsb_first, h_tx_enable;
    wire        h_map_wr;
    wire [1:0]  h_map_addr;
    wire        h_rate, h_track;
    wire [3:0]  h_fast_kp, h_fast_ki, h_narrow_kp, h_narrow_ki;
    wire [16:0] h_manual_trim;
    wire        cfg_tdm, cfg_mclk_512, cfg_msb_first, cfg_parity_bd, cfg_crc_refin, cfg_crc_refout;
    wire [7:0]  cfg_pre_block, cfg_pre_frame, cfg_pre_alt, cfg_los_timeout;
    wire [4:0]  cfg_n_cdr, cfg_n_viol, cfg_crc_first, cfg_crc_last;
    wire [3:0]  cfg_k_lock, cfg_k_loss, cfg_k_miss;
    wire [13:0] cfg_n_stable;
    wire [15:0] cfg_crc_poly, cfg_crc_init, cfg_crc_xorout;
    wire [9:0]  cfg_target_offset;
    wire [8:0]  cfg_settle_limit;
    wire [11:0] cfg_settle_frames;

    // Status
    wire        h_pll_lock, h_light, h_on;
    wire [1:0]  h_state, h_tx_mode;
    wire        h_locked, h_lock_stable, h_ring_closed, h_block_locked, h_bd_valid;
    wire        h_forwarding, h_settled;
    wire [3:0]  h_bd;
    wire [14:0] h_capture_level;
    wire [9:0]  h_control_level;
    wire [31:0] h_capture_word, h_control_word;
    wire        h_capture_taken, h_control_taken, h_capture_dropped, h_control_dropped;
    wire [16:0] h_trim;
    wire [2:0]  h_loop_state;
    wire        h_clock_ready, h_clock_fault, h_loop_ready;
    wire        h_lock_gained, h_lock_lost, h_block_lost, h_bmc_error, h_parity_error;
    wire        h_block, h_crc_error;
    logic       h_pll_lock_last, h_ring_closed_last;

    always_ff @(posedge clk_host) begin
        h_pll_lock_last    <= h_pll_lock;
        h_ring_closed_last <= h_ring_closed && !h_rst;
    end

    or25_host_regs host_regs (
        .clk(clk_host), .rst(h_rst),
        .bus_rd(h_bus_rd), .bus_wr(h_bus_wr), .bus_addr(h_bus_addr), .bus_wdata(h_bus_wdata),
        .bus_rdata(h_bus_rdata), .bus_taken(h_bus_taken),
        .core_ctrl_run(h_run), .core_ctrl_role(h_role), .core_ctrl_wake(h_wake),
        .core_ctrl_master_bd(h_master_bd), .core_ctrl_test_pattern(h_test_pattern),
        .capture_ctrl_streaming(h_streaming), .capture_ctrl_packet(h_packet),
        .capture_ctrl_control(h_control), .control_ctrl_enable(h_blocks),
        .audio_ctrl_tdm(cfg_tdm), .audio_ctrl_mclk_512(cfg_mclk_512),
        .audio_ctrl_rx_lsb_first(h_rx_lsb_first), .audio_ctrl_tx_lsb_first(h_tx_lsb_first),
        .audio_ctrl_tx_enable(h_tx_enable), .map_wr(h_map_wr), .map_addr(h_map_addr),
        .line_preamble_block(cfg_pre_block), .line_preamble_frame(cfg_pre_frame),
        .line_preamble_alt(cfg_pre_alt),
        .line_format_msb_first(cfg_msb_first), .line_format_parity_bd(cfg_parity_bd),
        .cdr_limits_n_cdr(cfg_n_cdr), .cdr_limits_n_viol(cfg_n_viol),
        .lock_limits_k_lock(cfg_k_lock), .lock_limits_k_loss(cfg_k_loss),
        .lock_limits_k_miss(cfg_k_miss), .lock_limits_los_timeout(cfg_los_timeout),
        .stable_limit_n_stable(cfg_n_stable),
        .crc_poly_poly(cfg_crc_poly), .crc_poly_init(cfg_crc_init),
        .crc_format_xorout(cfg_crc_xorout), .crc_format_refin(cfg_crc_refin),
        .crc_format_refout(cfg_crc_refout), .crc_format_first(cfg_crc_first),
        .crc_format_last(cfg_crc_last),
        .clock_ctrl_rate(h_rate), .clock_ctrl_track(h_track),
        .clock_ctrl_fast_kp(h_fast_kp), .clock_ctrl_fast_ki(h_fast_ki),
        .clock_ctrl_narrow_kp(h_narrow_kp), .clock_ctrl_narrow_ki(h_narrow_ki),
        .clock_trim_trim(h_manual_trim),
        .phase_limits_target_offset(cfg_target_offset),
        .phase_limits_settle_limit(cfg_settle_limit),
        .settle_frames_settle_frames(cfg_settle_frames),
        .core_status_pll_locked(h_pll_lock), .core_status_light(h_light),
        .core_status_tx_allowed(ALLOW_TX != 0),
        .core_status_frame_state(h_state), .core_status_frame_locked(h_locked),
        .core_status_lock_stable(h_lock_stable), .core_status_ring_closed(h_ring_closed),
        .core_status_block_locked(h_block_locked), .core_status_bd_valid(h_bd_valid),
        .core_status_bd(h_bd), .core_status_tx_mode(h_tx_mode),
        .core_status_forwarding(h_forwarding), .core_status_settled(h_settled),
        .capture_level_words(h_capture_level), .capture_data_word(h_capture_word),
        .control_level_words(h_control_level), .control_data_word(h_control_word),
        .clock_status_trim(h_trim), .clock_status_state(h_loop_state),
        .clock_status_ready(h_clock_ready),
        .ev_lock_gained(h_lock_gained), .ev_lock_lost(h_lock_lost),
        .ev_ring_changed(h_ring_closed != h_ring_closed_last),
        .ev_pll_lost(h_pll_lock_last && !h_pll_lock),
        .ev_capture_dropped(h_capture_dropped), .ev_control_dropped(h_control_dropped),
        .ev_clock_fault(h_clock_fault),
        .cnt_lock_count_low(h_lock_lost), .cnt_lock_count_high(h_block_lost),
        .cnt_frame_errors_low(h_bmc_error), .cnt_frame_errors_high(h_parity_error),
        .cnt_block_count_low(h_block), .cnt_block_count_high(h_crc_error),
        .capture_taken(h_capture_taken), .control_taken(h_control_taken),
        .irq_n(hspi_irq_n)
    );

    // ---- Clock control, on clk_host ----
    wire        h_scl_low, h_sda_low, scl_in, sda_in;
    wire        h_align, h_sum_valid, h_slip_valid, h_loop_event;
    wire [16:0] h_sum;
    wire [15:0] h_slip;
    or25_si5351 si5351 (
        .clk(clk_host), .rst(h_rst), .run_rate(h_rate), .run_trim(h_trim),
        .scl_low(h_scl_low), .sda_low(h_sda_low), .scl_in, .sda_in,
        .ready(h_clock_ready), .fault(h_clock_fault)
    );
    or25_clock_loop clock_loop (
        .clk(clk_host), .rst(h_rst), .run_rate(h_rate),
        .run_manual(!h_track), .run_manual_trim(h_manual_trim),
        .run_fast_kp(h_fast_kp), .run_fast_ki(h_fast_ki),
        .run_narrow_kp(h_narrow_kp), .run_narrow_ki(h_narrow_ki),
        .locked(h_locked), .sum_valid(h_loop_event && h_sum_valid), .sum(h_sum),
        .slip_valid(h_loop_event && h_slip_valid), .slip(h_slip),
        .trim(h_trim), .align(h_align), .state(h_loop_state), .ready(h_loop_ready)
    );

    // ---- Receive path ----
    wire [3:0] rx_q;
    wire       fast_rise, fast_fall;
    wire [1:0] cdr_n, cdr_ui, pre_n, pre_ui, pre0, pre1;
    wire       early, late, unused_jog;
    or25_rx_io rx_io (
        .clk_fast, .clk_sys, .pin_rx(fot_rx), .rx_q, .fast_rise, .fast_fall, .pin_test(rx_test)
    );
    or25_cdr cdr (
        .clk(clk_sys), .rst, .rx_q, .cfg_n_cdr, .cfg_n_viol,
        .ui_n(cdr_n), .ui(cdr_ui), .early, .late, .jog(unused_jog)
    );
    or25_preamble preamble (
        .clk(clk_sys), .rst, .in_n(cdr_n), .in_ui(cdr_ui),
        .cfg_pre_block, .cfg_pre_frame, .cfg_pre_alt,
        .out_n(pre_n), .out_ui(pre_ui), .out_pre0(pre0), .out_pre1(pre1)
    );

    // ---- Framing ----
    wire [1:0]  state, pos_n, pos_ui, frame_pre;
    wire        locked, checkpoint, lost, byte_valid, frame_end, frame_bmc_ok, frame_parity_ok;
    wire [9:0]  pos_cnt;
    wire [5:0]  byte_idx;
    wire [7:0]  byte_data;
    wire [3:0]  frame_bd, bd;
    wire        lock_stable, bd_valid, ring_closed;
    or25_frame_lock frame_lock (
        .clk(clk_sys), .rst, .in_n(pre_n), .in_ui(pre_ui), .in_pre0(pre0), .in_pre1(pre1),
        .cfg_k_lock, .cfg_k_loss, .cfg_los_timeout, .cfg_msb_first, .cfg_parity_bd,
        .state, .locked, .checkpoint, .lost, .pos_n, .pos_ui, .pos_cnt,
        .byte_valid, .byte_idx, .byte_data,
        .frame_end, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd
    );
    or25_ring_monitor ring_monitor (
        .clk(clk_sys), .rst, .frame_end, .lost, .frame_pre, .frame_bmc_ok, .frame_parity_ok,
        .frame_bd, .cfg_n_stable, .lock_stable, .bd_valid, .bd, .ring_closed
    );

    wire        block_locked, blk_wr_valid, blk_valid, blk_crc_ok;
    wire [4:0]  blk_wr_idx;
    wire [7:0]  blk_wr_data;
    wire [15:0] blk_err_mask;
    wire [3:0]  unused_frame_index;
    wire        unused_align_err, unused_block_err, unused_start_miss;
    or25_block_sync block_sync (
        .clk(clk_sys), .rst, .byte_valid, .byte_idx, .byte_data,
        .frame_end, .lost, .frame_pre, .frame_bmc_ok, .frame_parity_ok,
        .cfg_k_miss, .cfg_crc_poly, .cfg_crc_init, .cfg_crc_xorout, .cfg_crc_refin,
        .cfg_crc_refout, .cfg_crc_first, .cfg_crc_last,
        .block_locked, .frame_index(unused_frame_index),
        .wr_valid(blk_wr_valid), .wr_idx(blk_wr_idx), .wr_data(blk_wr_data),
        .blk_valid, .blk_err_mask, .blk_crc_ok,
        .align_err(unused_align_err), .block_err(unused_block_err), .start_miss(unused_start_miss)
    );

    // ---- Local frame counter and phase ----
    wire [9:0]  ui_cnt, phase_err;
    wire        ui_start, align, phase_valid, slip_valid, settled, sum_valid;
    wire [15:0] slip;
    wire [16:0] sum;
    or25_pfd pfd (
        .clk(clk_sys), .rst, .locked, .checkpoint, .early, .late, .align,
        .cfg_target_offset, .cfg_settle_limit, .cfg_settle_frames,
        .cfg_slip_frames(or25_pkg::SLIP_FRAMES),
        .local_cnt(ui_cnt), .local_start(ui_start), .phase_err, .phase_valid, .slip, .slip_valid, .settled
    );
    or25_phase_sum phase_sum (
        .clk(clk_sys), .rst, .locked, .phase_valid, .phase_err, .sum_valid, .sum
    );

    // ---- Audio output ----
    wire [2:0]  rx_map_slot, tx_map_slot;
    wire [7:0]  rx_entry, tx_entry;
    wire        rx_lsb_first, tx_lsb_first, tx_enable;
    wire [5:0]  audio_idx, payload_idx;
    wire [7:0]  audio_data, payload;  // for the audio output and for the master source
    wire        audio_active, slot_valid, cap_valid, sdin;
    wire [2:0]  slot_idx, cap_idx;
    wire [31:0] slot_word, cap_word;
    wire        unused_underflow, unused_overflow;
    or25_frame_buffer frame_buffer (
        .clk(clk_sys), .rst, .byte_valid, .byte_idx, .byte_data,
        .frame_end, .frame_bmc_ok, .frame_parity_ok, .lost, .bd_valid, .bd, .ui_start,
        .rd_idx(audio_idx), .rd_data(audio_data), .rd2_idx(payload_idx), .rd2_data(payload),
        .rd_active(audio_active), .underflow(unused_underflow), .overflow(unused_overflow)
    );
    or25_slot_map slot_map (
        .wr_clk(clk_host), .wr(h_map_wr), .wr_addr(h_map_addr), .wr_data(h_bus_wdata),
        .clk(clk_sys), .rx_slot(rx_map_slot), .rx_entry, .tx_slot(tx_map_slot), .tx_entry
    );
    or25_slot_rx slot_rx (
        .clk(clk_sys), .rst, .ui_start, .bd_valid, .bd,
        .map_slot(rx_map_slot), .map_entry(rx_entry),
        .run_lsb_first(rx_lsb_first),
        .rd_idx(audio_idx), .rd_data(audio_data), .rd_active(audio_active),
        .slot_valid, .slot_idx, .slot_word
    );
    or25_i2s i2s (
        .clk(clk_sys), .rst, .ui_cnt, .ui_start, .cfg_tdm, .cfg_mclk_512,
        .slot_valid, .slot_idx, .slot_word, .cap_valid, .cap_idx, .cap_word,
        .i2s_mclk, .i2s_bclk, .i2s_lrclk, .i2s_sdout, .i2s_sdin(sdin)
    );

    // ---- Records for the host ----
    wire        streaming, packet, control, blocks;
    wire        cap_rec_valid, cap_rec_commit, cap_rec_abort;
    wire        blk_rec_valid, blk_rec_commit, blk_rec_abort;
    wire [31:0] cap_rec_data, cap_rec_header, blk_rec_data, blk_rec_header;
    or25_capture capture (
        .clk(clk_sys), .rst, .run_streaming(streaming), .run_packet(packet),
        .run_control(control), .byte_valid, .byte_idx, .byte_data,
        .frame_end, .frame_pre, .frame_bmc_ok, .frame_parity_ok, .frame_bd, .lost,
        .rec_valid(cap_rec_valid), .rec_data(cap_rec_data), .rec_commit(cap_rec_commit),
        .rec_header(cap_rec_header), .rec_abort(cap_rec_abort)
    );
    or25_block_recorder block_recorder (
        .clk(clk_sys), .rst, .run_en(blocks),
        .wr_valid(blk_wr_valid), .wr_idx(blk_wr_idx), .wr_data(blk_wr_data),
        .blk_valid, .blk_err_mask, .blk_crc_ok,
        .rec_valid(blk_rec_valid), .rec_data(blk_rec_data), .rec_commit(blk_rec_commit),
        .rec_header(blk_rec_header), .rec_abort(blk_rec_abort)
    );
    or25_record_port #(.ADDR_BITS(14), .USE_SPRAM(1)) capture_port (
        .src_clk(clk_sys), .src_rst(rst),
        .rec_valid(cap_rec_valid), .rec_data(cap_rec_data), .rec_commit(cap_rec_commit),
        .rec_header(cap_rec_header), .rec_abort(cap_rec_abort),
        .clk(clk_host), .rst(!h_on), .word(h_capture_word), .taken(h_capture_taken),
        .level(h_capture_level), .dropped(h_capture_dropped)
    );
    or25_record_port #(.ADDR_BITS(9), .USE_SPRAM(0)) control_port (
        .src_clk(clk_sys), .src_rst(rst),
        .rec_valid(blk_rec_valid), .rec_data(blk_rec_data), .rec_commit(blk_rec_commit),
        .rec_header(blk_rec_header), .rec_abort(blk_rec_abort),
        .clk(clk_host), .rst(!h_on), .word(h_control_word), .taken(h_control_taken),
        .level(h_control_level), .dropped(h_control_dropped)
    );

    // ---- Transmitter ----
    wire       light, loop_ready, wake, test_pattern, forwarding;
    wire [1:0] role, tx_mode;
    wire [3:0] master_bd;
    generate
        if (ALLOW_TX != 0) begin : g_tx
            wire       forward_en, master_en, ins_req, byte_req, forward_ui, master_ui;
            wire [5:0] ins_idx, byte_req_idx;
            wire [7:0] ins_mask, ins_data, source_data;
            wire [1:0] source_pre;
            wire [3:0] source_bd;
            wire [6:0] source_status;

            or25_node_ctl #(.ALLOW_TX(ALLOW_TX)) node_ctl (
                .clk(clk_sys), .rst, .run_role(role), .run_wake(wake), .light, .settled,
                .loop_ready, .ui_start, .tx_mode, .forward_en, .master_en
            );
            or25_forward forward (
                .clk(clk_sys), .rst, .en(forward_en), .ui_cnt, .ui_start, .locked,
                .pos_n, .pos_ui, .pos_cnt,
                .cfg_pre_frame, .cfg_msb_first, .cfg_parity_bd,
                .ins_req, .ins_idx, .ins_mask, .ins_data, .forwarding, .tx_ui(forward_ui)
            );
            or25_master_source master_source (
                .clk(clk_sys), .rst, .en(master_en), .ui_cnt, .ui_start,
                .run_bd(master_bd), .run_pattern(test_pattern), .lock_stable,
                .byte_req, .byte_idx(byte_req_idx), .rd_idx(payload_idx), .rd_data(payload),
                .ins_mask, .ins_data, .pre_type(source_pre), .bd(source_bd),
                .status(source_status), .byte_data(source_data)
            );
            or25_tx_frame tx_frame (
                .clk(clk_sys), .rst, .en(master_en), .ui_cnt, .ui_start,
                .cfg_pre_block, .cfg_pre_frame, .cfg_pre_alt, .cfg_msb_first, .cfg_parity_bd,
                .pre_type(source_pre), .bd(source_bd), .status(source_status),
                .byte_req, .byte_idx(byte_req_idx), .byte_data(source_data), .tx_ui(master_ui)
            );
            // Only one of the two sources sends at a time, and the other one is all 0
            or25_slot_tx slot_tx (
                .clk(clk_sys), .rst, .ui_cnt, .ui_start, .run_en(tx_enable), .bd_valid, .bd,
                .map_slot(tx_map_slot), .map_entry(tx_entry), .run_lsb_first(tx_lsb_first),
                .cap_valid, .cap_idx, .cap_word,
                .ins_req(ins_req || byte_req), .ins_idx(ins_idx | byte_req_idx),
                .ins_mask, .ins_data
            );
            or25_tx_io tx_io (
                .clk_fast, .clk_sys, .mode(tx_mode), .tx_ui(forward_ui || master_ui),
                .fast_rise, .fast_fall, .pin_tx(fot_tx)
            );
        end else begin : g_no_tx
            // A constant, not a transmitter that is switched off
            assign fot_tx     = 1'b0;
            assign tx_mode    = 2'd0;
            assign forwarding = 1'b0;
            assign tx_map_slot = 3'd0;
            assign payload_idx = 6'd0;
            wire unused_tx = &{1'b0, light, loop_ready, wake, role, master_bd, test_pattern, tx_entry,
                               payload, tx_lsb_first, tx_enable, cap_valid, cap_idx, cap_word,
                               pos_n, pos_ui, pos_cnt, fast_rise, fast_fall, ui_start};
        end
    endgenerate

    // ---- Crossings to clk_host ----
    // A loss of the PLL and a reset of clk_sys may be shorter than a cycle of clk_host. These two
    // registers keep them until the next edge, so that both sides of a crossing always go into
    // reset together and no loss goes unseen.
    logic pll_was_off, sys_was_off;
    wire  h_pll_off, h_sys_off;
    always_ff @(posedge clk_host or negedge pll_lock) begin
        if (!pll_lock) pll_was_off <= 1'b1;
        else pll_was_off <= 1'b0;
    end
    always_ff @(posedge clk_host or negedge ring_on) begin
        if (!ring_on) sys_was_off <= 1'b1;
        else sys_was_off <= 1'b0;
    end
    or25_sync_bits #(.WIDTH(3)) sync_h_pins (
        .clk(clk_host), .d({pll_was_off, sys_was_off, !fot_rx_status}),
        .q({h_pll_off, h_sys_off, h_light})
    );
    assign h_pll_lock = !h_pll_off;
    assign h_on       = !h_sys_off;  // status and records from clk_sys count

    or25_sync_snapshot #(.WIDTH(15)) sync_h_status (
        .src_clk(clk_sys), .src_rst(rst),
        .src_data({state, locked, lock_stable, ring_closed, block_locked, bd_valid, bd, tx_mode,
                   forwarding, settled}),
        .dst_clk(clk_host), .dst_rst(!h_on),
        .dst_data({h_state, h_locked, h_lock_stable, h_ring_closed, h_block_locked, h_bd_valid,
                   h_bd, h_tx_mode, h_forwarding, h_settled})
    );

    logic       locked_last, block_locked_last;
    logic [6:0] pulses;
    wire  [6:0] h_pulses;
    always_ff @(posedge clk_sys) begin
        locked_last       <= locked && !rst;
        block_locked_last <= block_locked && !rst;
        pulses <= {7{!rst}} & {
            locked && !locked_last, lost, block_locked_last && !block_locked,
            frame_end && !frame_bmc_ok, frame_end && frame_bmc_ok && !frame_parity_ok,
            blk_valid, blk_valid && !blk_crc_ok
        };
    end
    generate
        for (genvar i = 0; i < 7; i = i + 1) begin : g_pulse
            or25_sync_pulse sync_h_pulse (
                .src_clk(clk_sys), .src_rst(rst), .src_pulse(pulses[i]),
                .dst_clk(clk_host), .dst_rst(h_rst), .dst_pulse(h_pulses[i])
            );
        end
    endgenerate
    assign {h_lock_gained, h_lock_lost, h_block_lost, h_bmc_error, h_parity_error, h_block,
            h_crc_error} = h_pulses;

    // The slip count and the phase sum of the same frame cross together, because the clock loop
    // must see them in the same cycle. The sum comes up to 2 cycles after the slip count.
    logic [3:0] event_delay;
    logic       has_sum, has_slip;
    always_ff @(posedge clk_sys) begin
        if (rst) begin
            event_delay <= 4'd0;
            has_sum     <= 1'b0;
            has_slip    <= 1'b0;
        end else begin
            event_delay <= {event_delay[2:0], (sum_valid || slip_valid) && event_delay == 4'd0};
            has_sum     <= sum_valid || (has_sum && !event_delay[3]);
            has_slip    <= slip_valid || (has_slip && !event_delay[3]);
        end
    end
    or25_sync_word #(.WIDTH(35)) sync_h_loop (
        .src_clk(clk_sys), .src_rst(rst), .src_valid(event_delay[3]),
        .src_data({has_sum, has_slip, sum, slip}),
        .dst_clk(clk_host), .dst_rst(!h_on), .dst_valid(h_loop_event),
        .dst_data({h_sum_valid, h_slip_valid, h_sum, h_slip})
    );

    // ---- Crossings to clk_sys ----
    // The transmitter is dark while the clock chip is being set up, because clk_ref stops then
    logic [1:0] h_role_now;
    always_ff @(posedge clk_host) h_role_now <= h_role & {2{h_clock_ready}};
    or25_sync_bits #(.WIDTH(17)) sync_settings (
        .clk(clk_sys),
        .d({!fot_rx_status, h_loop_ready, h_role_now, h_wake, h_master_bd, h_test_pattern,
            h_rx_lsb_first, h_tx_lsb_first, h_tx_enable,
            h_streaming, h_packet, h_control, h_blocks}),
        .q({light, loop_ready, role, wake, master_bd, test_pattern,
            rx_lsb_first, tx_lsb_first, tx_enable,
            streaming, packet, control, blocks})
    );
    or25_sync_pulse sync_align (
        .src_clk(clk_host), .src_rst(h_rst), .src_pulse(h_align),
        .dst_clk(clk_sys), .dst_rst(rst), .dst_pulse(align)
    );

    // ---- Pins ----
    // Released pins need a cell of their own: Yosys turns a plain 1'bz into a driven 0
    wire [4:0] unused_in;
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_miso (
        .PACKAGE_PIN(hspi_miso),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(spi_miso_oe),
        .D_OUT_0(spi_miso),
        .D_OUT_1(1'b0),
        .D_IN_0(unused_in[0]),
        .D_IN_1(unused_in[1])
    );
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_scl (
        .PACKAGE_PIN(i2c_scl),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(h_scl_low),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(scl_in),
        .D_IN_1(unused_in[2])
    );
    SB_IO #(
        .PIN_TYPE(6'b1010_01)
    ) io_sda (
        .PACKAGE_PIN(i2c_sda),
        .LATCH_INPUT_VALUE(1'b0),
        .CLOCK_ENABLE(1'b1),
        .INPUT_CLK(1'bz),
        .OUTPUT_CLK(1'bz),
        .OUTPUT_ENABLE(h_sda_low),
        .D_OUT_0(1'b0),
        .D_OUT_1(1'b0),
        .D_IN_0(sda_in),
        .D_IN_1(unused_in[3])
    );
    // or25_i2s wants one register before it
    logic sdin_q;
    always_ff @(posedge clk_sys) sdin_q <= i2s_sdin;
    assign sdin = sdin_q;
    assign unused_in[4] = 1'b0;

    // The two LED pins are open drain in hardware, so a 1 means "released". nextpnr-ice40 has no
    // SB_IO_OD cell.
    logic green, red;
    always_ff @(posedge clk_host) begin
        green <= h_locked;
        red   <= h_pll_lock && !h_light;
    end
    assign led_green_n = !green;
    assign led_red_n   = !red;
    assign uart_tx     = 1'b1;

    wire unused = &{1'b0, unused_in, uart_rx, h_pulses};
endmodule

`default_nettype wire
