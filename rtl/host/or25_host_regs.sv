// SPDX-License-Identifier: Apache-2.0
// Host registers with flat ports, specs/gateware.md section 6.4. The registers themselves are
// generated from rdl/or25_regs.rdl. This is the only module that uses their packed structs.
`default_nettype none

(* keep_hierarchy *)  // specs/gateware.md section 3.4
module or25_host_regs (
    input  wire         clk,
    input  wire         rst,
    // From or25_spi_slave
    input  wire         bus_rd,
    input  wire         bus_wr,
    input  wire  [7:0]  bus_addr,
    input  wire  [31:0] bus_wdata,
    output wire  [31:0] bus_rdata,
    input  wire         bus_taken,
    // Settings
    output wire         core_ctrl_run,
    output wire  [1:0]  core_ctrl_role,
    output wire         core_ctrl_wake,
    output wire  [3:0]  core_ctrl_master_bd,
    output wire         core_ctrl_test_pattern,
    output wire         capture_ctrl_streaming,
    output wire         capture_ctrl_packet,
    output wire         capture_ctrl_control,
    output wire         control_ctrl_enable,
    output wire         audio_ctrl_tdm,
    output wire         audio_ctrl_mclk_512,
    output wire         audio_ctrl_rx_lsb_first,
    output wire         audio_ctrl_tx_lsb_first,
    output wire         audio_ctrl_tx_enable,
    output wire  [7:0]  line_preamble_block,
    output wire  [7:0]  line_preamble_frame,
    output wire  [7:0]  line_preamble_alt,
    output wire         line_format_msb_first,
    output wire         line_format_parity_bd,
    output wire  [4:0]  cdr_limits_n_cdr,
    output wire  [4:0]  cdr_limits_n_viol,
    output wire  [3:0]  lock_limits_k_lock,
    output wire  [3:0]  lock_limits_k_loss,
    output wire  [3:0]  lock_limits_k_miss,
    output wire  [7:0]  lock_limits_los_timeout,
    output wire  [13:0] stable_limit_n_stable,
    output wire  [15:0] crc_poly_poly,
    output wire  [15:0] crc_poly_init,
    output wire  [15:0] crc_format_xorout,
    output wire         crc_format_refin,
    output wire         crc_format_refout,
    output wire  [4:0]  crc_format_first,
    output wire  [4:0]  crc_format_last,
    output wire         clock_ctrl_rate,
    output wire         clock_ctrl_track,
    output wire  [3:0]  clock_ctrl_fast_kp,
    output wire  [3:0]  clock_ctrl_fast_ki,
    output wire  [3:0]  clock_ctrl_narrow_kp,
    output wire  [3:0]  clock_ctrl_narrow_ki,
    output wire  [16:0] clock_trim_trim,
    output wire  [9:0]  phase_limits_target_offset,
    output wire  [8:0]  phase_limits_settle_limit,
    output wire  [11:0] settle_frames_settle_frames,
    // Status
    input  wire         core_status_pll_locked,
    input  wire         core_status_light,
    input  wire         core_status_tx_allowed,
    input  wire  [1:0]  core_status_frame_state,
    input  wire         core_status_frame_locked,
    input  wire         core_status_lock_stable,
    input  wire         core_status_ring_closed,
    input  wire         core_status_block_locked,
    input  wire         core_status_bd_valid,
    input  wire  [3:0]  core_status_bd,
    input  wire  [1:0]  core_status_tx_mode,
    input  wire         core_status_forwarding,
    input  wire         core_status_settled,
    input  wire  [14:0] capture_level_words,
    input  wire  [31:0] capture_data_word,
    input  wire  [9:0]  control_level_words,
    input  wire  [31:0] control_data_word,
    input  wire  [16:0] clock_status_trim,
    input  wire  [2:0]  clock_status_state,
    input  wire         clock_status_ready,
    // Events and counters, pulses of 1 cycle
    input  wire         ev_lock_gained,
    input  wire         ev_lock_lost,
    input  wire         ev_ring_changed,
    input  wire         ev_pll_lost,
    input  wire         ev_capture_dropped,
    input  wire         ev_control_dropped,
    input  wire         ev_clock_fault,
    input  wire         cnt_lock_count_low,
    input  wire         cnt_lock_count_high,
    input  wire         cnt_frame_errors_low,
    input  wire         cnt_frame_errors_high,
    input  wire         cnt_block_count_low,
    input  wire         cnt_block_count_high,
    // To or25_slot_map, with bus_wdata
    output wire         map_wr,
    output wire  [1:0]  map_addr,
    // FIFO ports
    output logic        capture_taken,
    output logic        control_taken,
    output logic        irq_n
);
    // Register numbers, as in rdl/or25_regs.rdl
    localparam logic [7:0] CAPTURE_DATA = 8'h0A;
    localparam logic [7:0] CONTROL_DATA = 8'h0E;

    or25_regs_pkg::or25_regs__in_t  status;
    or25_regs_pkg::or25_regs__out_t settings;

    // ---- Bus ----
    // The map has room for 64 registers. Reading has no side effects, so the generated block may
    // see a read in every cycle without a write. That takes less logic than bus_rd.
    logic        outside;
    logic [31:0] rdata;
    logic [31:0] regs_word, map_word;  // at most one of them is not 0
    wire         unused_stall_wr, unused_stall_rd, unused_rd_ack, unused_rd_err;
    wire         unused_wr_ack, unused_wr_err;

    always_comb outside = bus_addr[7:6] != 2'd0;

    or25_regs regs (
        .clk, .rst,
        .s_cpuif_req(!outside), .s_cpuif_req_is_wr(bus_wr),
        .s_cpuif_addr({bus_addr[5:0], 2'b00}),
        .s_cpuif_wr_data(bus_wdata), .s_cpuif_wr_biten(32'hFFFF_FFFF),
        .s_cpuif_req_stall_wr(unused_stall_wr), .s_cpuif_req_stall_rd(unused_stall_rd),
        .s_cpuif_rd_ack(unused_rd_ack), .s_cpuif_rd_err(unused_rd_err), .s_cpuif_rd_data(rdata),
        .s_cpuif_wr_ack(unused_wr_ack), .s_cpuif_wr_err(unused_wr_err),
        .hwif_in(status), .hwif_out(settings)
    );

    always_ff @(posedge clk) begin
        if (rst || outside) regs_word <= 32'd0;
        else regs_word <= rdata;
        if (rst) begin
            capture_taken <= 1'b0;
            control_taken <= 1'b0;
        end else begin
            capture_taken <= bus_taken && bus_addr == CAPTURE_DATA;
            control_taken <= bus_taken && bus_addr == CONTROL_DATA;
        end
    end

    // ---- Slot maps ----
    // The generated block only decodes their addresses. For reading there is a memory with a word
    // for each register number, in which only the words of the slot maps are ever written.
    wire rx_req = settings.RX_MAP.req;
    wire tx_req = settings.TX_MAP.req;
    assign map_wr   = bus_wr && (rx_req || tx_req);
    assign map_addr = {tx_req, bus_addr[0]};

    (* ram_style = "block" *) logic [31:0] map_words [0:255];
    initial for (int i = 0; i < 256; i = i + 1) map_words[i] = 32'd0;
    always @(posedge clk) begin  // always_ff allows no initial value
        if (map_wr) map_words[bus_addr] <= bus_wdata;
        map_word <= map_words[bus_addr];
        // Never read then. Saying so saves the logic for a defined result in the block RAM.
        if (map_wr) map_word <= 'x;
    end
    assign bus_rdata = regs_word | map_word;

    assign status.RX_MAP.rd_data = 32'd0;
    assign status.TX_MAP.rd_data = 32'd0;
    assign status.RX_MAP.rd_ack  = rx_req && !bus_wr;
    assign status.TX_MAP.rd_ack  = tx_req && !bus_wr;
    assign status.RX_MAP.wr_ack  = rx_req && bus_wr;
    assign status.TX_MAP.wr_ack  = tx_req && bus_wr;

    // ---- Events ----
    logic        capture_ready, control_ready;
    wire  [6:0]  pending, enabled_events;
    wire  [1:0]  enabled_conditions;
    wire  [14:0] threshold;

    always_comb begin
        control_ready = control_level_words != 10'd0;
        capture_ready = capture_level_words != 15'd0 &&
                        capture_level_words >= threshold;
    end

    always_ff @(posedge clk) begin
        irq_n <= rst || ((pending & enabled_events) == 7'd0 &&
                         ({control_ready, capture_ready} & enabled_conditions) == 2'd0);
    end

    // ---- Names ----
    // With assign only: Icarus Verilog 12 misses changes of struct members in always blocks
    assign threshold          = settings.CAPTURE_CTRL.threshold.value;
    assign enabled_events     = settings.IRQ_ENABLE.events.value;
    assign enabled_conditions = settings.IRQ_ENABLE.conditions.value;
    assign pending[0] = settings.IRQ_STATUS.lock_gained.value;
    assign pending[1] = settings.IRQ_STATUS.lock_lost.value;
    assign pending[2] = settings.IRQ_STATUS.ring_changed.value;
    assign pending[3] = settings.IRQ_STATUS.pll_lost.value;
    assign pending[4] = settings.IRQ_STATUS.capture_dropped.value;
    assign pending[5] = settings.IRQ_STATUS.control_dropped.value;
    assign pending[6] = settings.IRQ_STATUS.clock_fault.value;

    assign core_ctrl_run = settings.CORE_CTRL.run.value;
    assign core_ctrl_role = settings.CORE_CTRL.role.value;
    assign core_ctrl_wake = settings.CORE_CTRL.wake.value;
    assign core_ctrl_master_bd = settings.CORE_CTRL.master_bd.value;
    assign core_ctrl_test_pattern = settings.CORE_CTRL.test_pattern.value;
    assign capture_ctrl_streaming = settings.CAPTURE_CTRL.streaming.value;
    assign capture_ctrl_packet = settings.CAPTURE_CTRL.packet.value;
    assign capture_ctrl_control = settings.CAPTURE_CTRL.control.value;
    assign control_ctrl_enable = settings.CONTROL_CTRL.enable.value;
    assign audio_ctrl_tdm = settings.AUDIO_CTRL.tdm.value;
    assign audio_ctrl_mclk_512 = settings.AUDIO_CTRL.mclk_512.value;
    assign audio_ctrl_rx_lsb_first = settings.AUDIO_CTRL.rx_lsb_first.value;
    assign audio_ctrl_tx_lsb_first = settings.AUDIO_CTRL.tx_lsb_first.value;
    assign audio_ctrl_tx_enable = settings.AUDIO_CTRL.tx_enable.value;
    assign line_preamble_block = settings.LINE_PREAMBLE.block.value;
    assign line_preamble_frame = settings.LINE_PREAMBLE.frame.value;
    assign line_preamble_alt = settings.LINE_PREAMBLE.alt.value;
    assign line_format_msb_first = settings.LINE_FORMAT.msb_first.value;
    assign line_format_parity_bd = settings.LINE_FORMAT.parity_bd.value;
    assign cdr_limits_n_cdr = settings.CDR_LIMITS.n_cdr.value;
    assign cdr_limits_n_viol = settings.CDR_LIMITS.n_viol.value;
    assign lock_limits_k_lock = settings.LOCK_LIMITS.k_lock.value;
    assign lock_limits_k_loss = settings.LOCK_LIMITS.k_loss.value;
    assign lock_limits_k_miss = settings.LOCK_LIMITS.k_miss.value;
    assign lock_limits_los_timeout = settings.LOCK_LIMITS.los_timeout.value;
    assign stable_limit_n_stable = settings.STABLE_LIMIT.n_stable.value;
    assign crc_poly_poly = settings.CRC_POLY.poly.value;
    assign crc_poly_init = settings.CRC_POLY.init.value;
    assign crc_format_xorout = settings.CRC_FORMAT.xorout.value;
    assign crc_format_refin = settings.CRC_FORMAT.refin.value;
    assign crc_format_refout = settings.CRC_FORMAT.refout.value;
    assign crc_format_first = settings.CRC_FORMAT.first.value;
    assign crc_format_last = settings.CRC_FORMAT.last.value;
    assign clock_ctrl_rate = settings.CLOCK_CTRL.rate.value;
    assign clock_ctrl_track = settings.CLOCK_CTRL.track.value;
    assign clock_ctrl_fast_kp = settings.CLOCK_CTRL.fast_kp.value;
    assign clock_ctrl_fast_ki = settings.CLOCK_CTRL.fast_ki.value;
    assign clock_ctrl_narrow_kp = settings.CLOCK_CTRL.narrow_kp.value;
    assign clock_ctrl_narrow_ki = settings.CLOCK_CTRL.narrow_ki.value;
    assign clock_trim_trim = settings.CLOCK_TRIM.trim.value;
    assign phase_limits_target_offset = settings.PHASE_LIMITS.target_offset.value;
    assign phase_limits_settle_limit = settings.PHASE_LIMITS.settle_limit.value;
    assign settle_frames_settle_frames = settings.SETTLE_FRAMES.settle_frames.value;

    assign status.CORE_STATUS.pll_locked.next = core_status_pll_locked;
    assign status.CORE_STATUS.light.next = core_status_light;
    assign status.CORE_STATUS.tx_allowed.next = core_status_tx_allowed;
    assign status.CORE_STATUS.frame_state.next = core_status_frame_state;
    assign status.CORE_STATUS.frame_locked.next = core_status_frame_locked;
    assign status.CORE_STATUS.lock_stable.next = core_status_lock_stable;
    assign status.CORE_STATUS.ring_closed.next = core_status_ring_closed;
    assign status.CORE_STATUS.block_locked.next = core_status_block_locked;
    assign status.CORE_STATUS.bd_valid.next = core_status_bd_valid;
    assign status.CORE_STATUS.bd.next = core_status_bd;
    assign status.CORE_STATUS.tx_mode.next = core_status_tx_mode;
    assign status.CORE_STATUS.forwarding.next = core_status_forwarding;
    assign status.CORE_STATUS.settled.next = core_status_settled;
    assign status.CAPTURE_LEVEL.words.next = capture_level_words;
    assign status.CAPTURE_DATA.word.next = capture_data_word;
    assign status.CONTROL_LEVEL.words.next = control_level_words;
    assign status.CONTROL_DATA.word.next = control_data_word;
    assign status.CLOCK_STATUS.trim.next = clock_status_trim;
    assign status.CLOCK_STATUS.state.next = clock_status_state;
    assign status.CLOCK_STATUS.ready.next = clock_status_ready;
    assign status.IRQ_STATUS.capture_ready.next = capture_ready;
    assign status.IRQ_STATUS.control_ready.next = control_ready;

    assign status.IRQ_STATUS.lock_gained.hwset = ev_lock_gained;
    assign status.IRQ_STATUS.lock_lost.hwset = ev_lock_lost;
    assign status.IRQ_STATUS.ring_changed.hwset = ev_ring_changed;
    assign status.IRQ_STATUS.pll_lost.hwset = ev_pll_lost;
    assign status.IRQ_STATUS.capture_dropped.hwset = ev_capture_dropped;
    assign status.IRQ_STATUS.control_dropped.hwset = ev_control_dropped;
    assign status.IRQ_STATUS.clock_fault.hwset = ev_clock_fault;
    assign status.LOCK_COUNT.low.incr = cnt_lock_count_low;
    assign status.LOCK_COUNT.high.incr = cnt_lock_count_high;
    assign status.FRAME_ERRORS.low.incr = cnt_frame_errors_low;
    assign status.FRAME_ERRORS.high.incr = cnt_frame_errors_high;
    assign status.BLOCK_COUNT.low.incr = cnt_block_count_low;
    assign status.BLOCK_COUNT.high.incr = cnt_block_count_high;

    wire unused_bus_rd = bus_rd;
    wire unused_maps   = &{1'b0, settings.RX_MAP, settings.TX_MAP};
    // The host reads the counters inside the generated block
    wire unused_counts = &{1'b0, settings.LOCK_COUNT, settings.FRAME_ERRORS, settings.BLOCK_COUNT};
endmodule

`default_nettype wire
