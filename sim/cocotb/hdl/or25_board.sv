// SPDX-License-Identifier: Apache-2.0
// or25_top and what is around its pins: the clock output of the Si5351A, the I2C lines, the fibre,
// an SPI host and an audio codec. All fast work is done here, because a Python step for each edge
// would take longer than the design itself. The Python side is sim/cocotb/or25_board.py, which
// explains the signals. For simulation only. Needs a time unit of 1 ns.
`default_nettype none

module or25_board #(
    parameter ALLOW_TX = 0
);
    wire  fot_rx, fot_rx_status, fot_tx, rx_test;
    wire  i2c_scl, i2c_sda;
    wire  hspi_miso, hspi_irq_n;
    wire  i2s_mclk, i2s_bclk, i2s_lrclk, i2s_sdout;
    wire  led_green_n, led_red_n, uart_tx;
    logic clk_ref = 1'b0;
    logic hspi_cs_n, hspi_sck, hspi_mosi;  // the first edge of hspi_cs_n is a reset
    logic i2s_sdin = 1'b0;
    logic uart_rx = 1'b1;

    or25_top
`ifndef OR25_NETLIST  // a netlist has no parameters any more
    #(.ALLOW_TX(ALLOW_TX))
`endif
    top (.*);

    // ---- Clock output of the Si5351A ----
    // The ideal time of each edge is kept, so the rounding to 1 ps does not add up
    logic ref_on = 1'b0;
    real  ref_half = 20.0;  // ns
    real  ref_time;

    always begin : reference
        if (!ref_on) begin
            wait (ref_on);
            ref_time = $realtime;
        end
        clk_ref  = ~clk_ref;
        ref_time = ref_time + ref_half;
        #(ref_time - $realtime);
    end

    // ---- I2C lines ----
    // Three strengths tell who drives a line: the module strong, the chip pull, the resistor weak
    logic   chip_scl_low = 1'b0, chip_sda_low = 1'b0;
    logic   scl_low = 1'b0, sda_low = 1'b0;  // what the module pulls low
    integer i2c_high = 0;  // how often it was seen to drive a line high or to an unknown level
    logic [8*3-1:0] scl_strength, sda_strength;
    logic   poll = 1'b0;

    assign (pull0, pull1) i2c_scl = chip_scl_low ? 1'b0 : 1'bz;
    assign (pull0, pull1) i2c_sda = chip_sda_low ? 1'b0 : 1'bz;
    assign (weak0, weak1) i2c_scl = 1'b1;
    assign (weak0, weak1) i2c_sda = 1'b1;

    // While the chip pulls, the level does not show what the module does
    always begin
        #50;
        if (chip_scl_low || chip_sda_low) poll = !poll;
    end
    always begin
        #997 look_at_i2c;
    end
    always @(i2c_scl or i2c_sda or poll) look_at_i2c;

    task look_at_i2c;
        begin
            $sformat(scl_strength, "%v", i2c_scl);
            $sformat(sda_strength, "%v", i2c_sda);
            if (scl_low !== (scl_strength == "St0")) scl_low = scl_strength == "St0";
            if (sda_low !== (sda_strength == "St0")) sda_low = sda_strength == "St0";
            // The registers of the module are unknown until its clock starts
            if ($realtime > 1200.0) begin
                if (scl_strength != "St0" && scl_strength != "Pu0" && scl_strength != "We1") i2c_high = i2c_high + 1;
                if (sda_strength != "St0" && sda_strength != "Pu0" && sda_strength != "We1") i2c_high = i2c_high + 1;
            end
        end
    endtask

    // ---- Light at the receiver ----
    // Plays UIs from a memory, 1024 in each word, the first one on top. A segment goes from
    // light_first to light_end. Then comes the next one, if light_queued is set, or the same one
    // from light_again on, or the dark if light_again is negative.
    localparam LIGHT_WORDS = 8192;
    logic [1023:0]  uis[0:LIGHT_WORDS-1];
    logic [8*512-1:0] light_path;
    integer         load_first, load_last;
    logic           load = 1'b0;
    integer         light_first, light_end, light_again;
    logic           light_queued = 1'b0;
    logic           light_stop = 1'b0;
    logic           lit = 1'b0;       // the player is on
    logic           light_level = 1'b0;
    integer         light_passes = 0; // how often a segment has ended
    real            ui_time = 20.345; // ns
    real            light_dcd = 0.0, light_jitter = 0.0;  // UI, peak to peak
    integer         light_seed = 1;
    integer         position, segment_end, again, still;
    real            light_time;
    logic           ui, flip;

    always @(posedge load) begin
        $readmemh(light_path, uis, load_first, load_last);
        load = 1'b0;
    end

    task next_segment;
        begin
            position     = light_first;
            segment_end  = light_end;
            again        = light_again;
            light_queued = 1'b0;
        end
    endtask

    always begin : light
        if (!lit) begin
            wait (light_queued);
            light_stop = 1'b0;
            next_segment;
            light_time = $realtime + ui_time;
            flip       = 1'b0;
            still      = 0;
            lit        = 1'b1;
        end
        ui = uis[position>>10][1023-(position&1023)] ^ flip;
        if (ui !== light_level) begin
            still = 0;
            #(light_time - $realtime + ui_time * ((ui ? -0.5 : 0.5) * light_dcd +
                light_jitter * $dist_uniform(light_seed, -5000, 5000) / 10000.0));
            if (!light_stop) light_level = ui;
        end else if (still == 32) begin
            still = 0;
            #(light_time - $realtime);
        end
        still      = still + 1;
        light_time = light_time + ui_time;
        position   = position + 1;
        if (position == segment_end) begin
            light_passes = light_passes + 1;
            if (light_queued) next_segment;
            else if (again >= 0) position = again;
            else light_stop = 1'b1;
            // Every frame begins with an edge
            flip = uis[position>>10][1023-(position&1023)] == light_level;
            if (light_stop) #(light_time - $realtime);
        end
        if (light_stop) begin
            light_level = 1'b0;
            lit         = 1'b0;
            light_stop  = 1'b0;
        end
    end

    // Or the node's own light after a while, as on a ring of one node
    logic loop = 1'b0;
    real  loop_time = 100.0;  // ns
    logic loop_level = 1'b0;
    logic loop_lit = 1'b0;
    real  loop_edge = 0.0;
    always @(fot_tx) loop_level <= #(loop_time) fot_tx;
    always @(loop_level) begin
        loop_edge = $realtime;
        loop_lit  = 1'b1;
    end
    always begin
        #1000;
        if ($realtime - loop_edge > 5000.0) loop_lit = 1'b0;
    end

    logic status_force = 1'b0, status_level = 1'b1;
    logic rx_force = 1'b0, rx_level = 1'b0;
    assign fot_rx        = rx_force ? rx_level : loop ? loop_level : light_level;
    assign fot_rx_status = status_force ? status_level : loop ? !loop_lit : !lit;

    // ---- Light of the transmitter ----
    // The runs between the edges in units of tx_unit, as UIs in the format of the memory above.
    // A long run is cut to 256 units.
    localparam TX_WORDS = 8192;
    logic          tx_not_dark = 1'b0;  // fot_tx had another value than 0 since this was cleared
    logic          tx_record = 1'b0;
    real           tx_unit = 20.345;    // ns
    real           tx_worst;            // largest distance of an edge from the grid, in units
    logic [1023:0] tx_uis[0:TX_WORDS-1];
    logic [1023:0] tx_word;
    integer        tx_count;
    real           tx_edge, tx_run;
    logic          tx_level;
    integer        tx_n, tx_k;

    initial #0.001 if (fot_tx !== 1'b0) tx_not_dark = 1'b1;
    always @(fot_tx) if (fot_tx !== 1'b0) tx_not_dark = 1'b1;
    always @(posedge tx_record) begin
        tx_count = 0;
        tx_worst = 0.0;
        tx_edge  = $realtime;
        tx_level = fot_tx;
    end
    always @(fot_tx) if (tx_record) begin
        #0.01;  // no pulse of no length counts
        if (fot_tx !== tx_level) begin
            tx_run = ($realtime - 0.01 - tx_edge) / tx_unit;
            tx_n   = $rtoi(tx_run + 0.5);
            if (tx_n < 256 && tx_run - tx_n > tx_worst) tx_worst = tx_run - tx_n;
            if (tx_n < 256 && tx_n - tx_run > tx_worst) tx_worst = tx_n - tx_run;
            if (tx_n > 256) tx_n = 256;
            for (tx_k = 0; tx_k < tx_n && tx_count < 1024 * TX_WORDS; tx_k = tx_k + 1) begin
                tx_word  = {tx_word[1022:0], tx_level};
                tx_count = tx_count + 1;
                if (tx_count % 1024 == 0) tx_uis[tx_count/1024-1] = tx_word;
            end
            tx_edge  = $realtime - 0.01;
            tx_level = fot_tx;
        end
    end

    // ---- Pins that are constant, at least at some times ----
    logic i2s_moved = 1'b0;  // one of the i2s_ outputs was not 0 since this was cleared
    logic uart_moved = 1'b0; // uart_tx was not 1
    always @(i2s_moved or i2s_mclk or i2s_bclk or i2s_lrclk or i2s_sdout)
        if ({i2s_mclk, i2s_bclk, i2s_lrclk, i2s_sdout} !== 4'd0) i2s_moved = 1'b1;
    initial #0.001 if (uart_tx !== 1'b1) uart_moved = 1'b1;
    always @(uart_tx) if (uart_tx !== 1'b1) uart_moved = 1'b1;

    // ---- SPI host ----
    localparam SPI_WORDS = 513;
    integer                  spi_bits;       // bits of the transfer
    logic [32*SPI_WORDS-1:0] spi_sent;       // word 0 at the bottom, its first bit on top
    logic [32*SPI_WORDS-1:0] spi_got;
    logic [31:0]             spi_out, spi_in;
    real                     spi_half, spi_lead, spi_trail;  // ns
    logic                    spi_go = 1'b0;
    integer                  spi_bad = -1;   // first bit in which hspi_miso was not stable or unknown
    logic                    spi_early;
    integer                  spi_n;
    integer                  miso_held = 0;  // how often hspi_miso was driven without hspi_cs_n

    always @(posedge spi_go) begin
        hspi_cs_n = 1'b0;
        spi_bad   = -1;
        spi_in    = 32'd0;
        #(spi_lead - spi_half);
        for (spi_n = 0; spi_n < spi_bits; spi_n = spi_n + 1) begin
            if (spi_n % 32 == 0) spi_out = spi_sent[spi_n+:32];
            hspi_mosi = spi_out[31];
            spi_out   = spi_out << 1;
            #(spi_half);
            spi_early = hspi_miso;
            hspi_sck  = 1'b1;
            #(spi_half);
            if (hspi_miso !== spi_early || (hspi_miso !== 1'b0 && hspi_miso !== 1'b1)) begin
                if (spi_bad < 0) spi_bad = spi_n;
            end
            spi_in = {spi_in[30:0], hspi_miso};
            if (spi_n % 32 == 31) spi_got[32*(spi_n/32)+:32] = spi_in;
            hspi_sck = 1'b0;
        end
        #(spi_trail);
        hspi_cs_n = 1'b1;
        spi_go    = 1'b0;
    end
    always @(hspi_cs_n or hspi_miso) begin
        #1;
        if (hspi_cs_n === 1'b1 && hspi_miso !== 1'bz) miso_held = miso_held + 1;
    end

    // ---- Audio codec ----
    // It knows nothing but the clocks. It samples with the rising edge of i2s_bclk and changes its
    // data after the falling one. The words of a frame are in one vector, slot 0 on top.
    localparam I2S_FRAMES = 8192;
    logic         i2s_on = 1'b0;
    logic         i2s_tdm = 1'b0;
    logic [255:0] i2s_got[0:I2S_FRAMES-1];
    integer       i2s_count;               // frames received
    integer       i2s_short;               // frames with a wrong number of bits
    integer       i2s_unstable;            // changes of data or i2s_lrclk while i2s_bclk is high
    integer       i2s_mclks;               // rising edges of i2s_mclk in the last frame
    logic [255:0] i2s_send[0:I2S_FRAMES-1];
    integer       i2s_sent;                // frames begun
    integer       i2s_length = 0;          // frames to send, again and again
    real          i2s_delay = 20.0;        // ns, from the falling edge of i2s_bclk to the data
    logic [255:0] i2s_shift, i2s_out;
    logic         i2s_running, i2s_last, i2s_sending;
    integer       i2s_n, i2s_m, i2s_place;

    wire i2s_begins = i2s_lrclk === i2s_tdm && i2s_last === !i2s_tdm;
    always @(posedge i2s_on) begin
        i2s_count    = 0;
        i2s_short    = 0;
        i2s_unstable = 0;
        i2s_mclks    = 0;
        i2s_m        = 0;
        i2s_n        = 0;
        i2s_sent     = 0;
        i2s_running  = 1'b0;
        i2s_sending  = 1'b0;
        i2s_last     = 1'bx;
    end
    always @(posedge i2s_mclk) i2s_m = i2s_m + 1;
    always @(posedge i2s_bclk) if (i2s_on) begin
        i2s_shift = {i2s_shift[254:0], i2s_sdout};
        i2s_n     = i2s_n + 1;
        if (i2s_begins) begin
            if (i2s_running && i2s_n == (i2s_tdm ? 256 : 64)) begin
                i2s_got[i2s_count%I2S_FRAMES] = i2s_tdm ? i2s_shift : i2s_shift << 192;
                i2s_count = i2s_count + 1;
                i2s_mclks = i2s_m;
            end else if (i2s_running) i2s_short = i2s_short + 1;
            i2s_running = 1'b1;
            i2s_n       = 0;
            i2s_m       = 0;
            // The first bit of the frame follows the next falling edge
            i2s_sending = i2s_length > 0;
            if (i2s_sending) begin
                i2s_out  = i2s_send[i2s_sent%i2s_length];
                i2s_sent = i2s_sent + 1;
            end
        end
        i2s_last = i2s_lrclk;
    end
    always @(negedge i2s_bclk) if (i2s_on && i2s_sending) begin
        i2s_sdin <= #(i2s_delay) i2s_out[255];
        i2s_out = i2s_out << 1;
    end
    always @(i2s_lrclk or i2s_sdout) if (i2s_on) begin
        #0.01 if (i2s_bclk !== 1'b0) i2s_unstable = i2s_unstable + 1;
    end
endmodule

`default_nettype wire
