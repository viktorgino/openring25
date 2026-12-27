// SPDX-License-Identifier: Apache-2.0
// Sends the received frames again with the local clock, specs/gateware.md section 4.4.
// As in or25_tx_frame, everything on the transmit side is decoded from the frame counter, so a
// jump of the counter does no harm beyond the frame in progress.
`default_nettype none

module or25_forward (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    input  wire  [9:0] ui_cnt,
    input  wire        locked,
    input  wire  [1:0] pos_n,
    input  wire  [1:0] pos_ui,
    input  wire  [9:0] pos_cnt,
    input  wire  [7:0] cfg_pre_frame,
    input  wire        cfg_msb_first,
    input  wire        cfg_parity_bd,
    output logic       ins_req,
    output logic [5:0] ins_idx,
    input  wire  [7:0] ins_mask,
    input  wire  [7:0] ins_data,
    output logic       forwarding,
    output logic       tx_ui
);
    // ---- Receive side: elastic buffer ----
    // The buffer takes a pair of UIs when the second one arrives, so one write per cycle is
    // enough. The UIs of a frame are stored as if the level before the frame was 0, because
    // or25_bmc_tx wants preambles in this form.
    (* ram_style = "block", no_rw_check *) logic [1:0] pairs [0:15];
    logic       pair_done, even_ui, odd_ui;
    logic       held_ui;       // newest UI
    logic       last_odd;      // last UI of the pair before
    logic       last_msb;      // pair before was in the second half of a frame
    logic       first_pair;
    logic       base, base_next;  // level before the frame
    logic       started;       // the start of a frame has arrived since the lock

    always_comb begin
        pair_done  = pos_n[1] || (pos_n[0] && pos_cnt[0]);
        even_ui    = pos_cnt[0] ? held_ui : pos_ui[0];
        odd_ui     = pos_cnt[0] ? pos_ui[0] : pos_ui[1];
        first_pair = last_msb && !pos_cnt[9];
        base_next  = first_pair ? last_odd : base;
    end

    always_ff @(posedge clk) begin
        if (pair_done) pairs[pos_cnt[4:1]] <= {even_ui, odd_ui} ^ {2{base_next}};
    end

    always_ff @(posedge clk) begin
        held_ui <= pos_n[1] ? pos_ui[1] : pos_n[0] ? pos_ui[0] : held_ui;
        if (pair_done) begin
            last_odd <= odd_ui;
            base     <= base_next;
        end
        if (rst || !locked) begin
            last_msb <= 1'b0;
            started  <= 1'b0;
        end else if (pair_done) begin
            last_msb <= pos_cnt[9];
            started  <= started || first_pair;
        end
    end

    // ---- Transmit stage 1: buffer output, decoded position and inserted bits ----
    logic       frame_start;
    logic       active, spoil;         // spoil: send a wrong parity bit
    logic       half;                  // second UI of a symbol
    logic [1:0] pair;                  // symbol of the preamble
    logic       in_pre, in_parity, no_parity;
    logic [1:0] rx;                    // UIs of the symbol, the first one on top
    logic       insertable;
    logic [7:0] mask, data;
    logic [2:0] bit_no;
    logic       mask_bit, data_bit;

    always_comb begin
        frame_start = ui_cnt == 10'd0;
        insertable  = forwarding && ui_cnt[9:4] < 6'd62;  // the next byte is one of 1 to 62
        bit_no      = ui_cnt[3:1] ^ {3{cfg_msb_first}};
    end

    always_ff @(posedge clk) rx <= pairs[ui_cnt[4:1]];

    always_ff @(posedge clk) begin
        half      <= ui_cnt[0];
        pair      <= ui_cnt[2:1];
        in_pre    <= ui_cnt[9:3] == 7'd0;
        in_parity <= ui_cnt[9:1] == 9'd511;
        no_parity <= ui_cnt[9:3] == 7'd0 || (ui_cnt[9:3] == 7'd1 && !cfg_parity_bd);
        if (rst) begin
            active     <= 1'b0;
            forwarding <= 1'b0;
            spoil      <= 1'b1;
        end else if (frame_start) begin
            active     <= en;
            forwarding <= en && started && locked;
            spoil      <= !(started && locked);
        end else begin
            spoil      <= spoil || !locked;
        end
    end

    // The mask is 0 for all bits that must not change
    always_ff @(posedge clk) begin
        if (!rst && insertable && ui_cnt[3:0] == 4'd12) begin
            ins_req <= 1'b1;
            ins_idx <= ui_cnt[9:4] + 6'd1;
        end else begin
            ins_req <= 1'b0;
            ins_idx <= 6'd0;
        end
        if (frame_start) mask <= 8'd0;
        else if (ui_cnt[3:0] == 4'd14) mask <= insertable ? ins_mask : 8'd0;
        if (ui_cnt[3:0] == 4'd14) data <= ins_data;
        mask_bit <= mask[bit_no];
        data_bit <= data[bit_no];
    end

    // ---- Transmit stage 2: errors, parity and symbols ----
    logic       rx_bit, tx_bit;
    logic       last_rx;               // last UI of the symbol before
    logic       code_err, code_err_next;
    logic       rx_parity, tx_parity;
    logic       sym_valid, sym_raw, sym_first, dark;
    logic [1:0] sym, filler_pre;

    always_comb begin
        rx_bit        = rx[1] ^ rx[0];
        code_err_next = code_err || rx[1] == last_rx;
        tx_bit        = forwarding && (mask_bit ? data_bit : rx_bit);
        case (pair)
            2'd0:    filler_pre = cfg_pre_frame[7:6];
            2'd1:    filler_pre = cfg_pre_frame[5:4];
            2'd2:    filler_pre = cfg_pre_frame[3:2];
            default: filler_pre = cfg_pre_frame[1:0];
        endcase
    end

    always_ff @(posedge clk) begin
        if (!half) begin
            last_rx  <= rx[0];
            code_err <= !in_pre && code_err_next;
            if (no_parity) begin
                rx_parity <= 1'b0;
                tx_parity <= 1'b0;
            end else begin
                rx_parity <= rx_parity ^ rx_bit;
                tx_parity <= tx_parity ^ tx_bit;
            end
            if (in_pre) sym <= forwarding ? rx : filler_pre;
            else if (in_parity) sym <= {1'b0, tx_parity ^ (spoil || code_err_next
                                                           || rx_parity != rx_bit)};
            else sym <= {1'b0, tx_bit};
        end
        sym_raw   <= in_pre;
        sym_first <= in_pre && pair == 2'd0;
        sym_valid <= !rst && active && !half;
        dark      <= !active;
    end

    // Without this reset, a symbol cut off by a jump would light the first UI of a dark frame
    or25_bmc_tx bmc_tx (
        .clk, .rst(rst || dark), .sym_valid, .sym_raw, .sym_first, .sym, .tx_ui
    );

    wire unused_pos = &{1'b0, pos_cnt[8:5]};
endmodule

`default_nettype wire
