// SPDX-License-Identifier: Apache-2.0
// Finds the frames and decodes them, specs/gateware.md section 4.1.
// Stage 1 reduces each of the two UIs of a cycle to what the state machine needs. Stage 2 takes
// both through the state machine in one cycle and holds the outputs.
`default_nettype none

module or25_frame_lock (
    input  wire        clk,
    input  wire        rst,
    input  wire  [1:0] in_n,
    input  wire  [1:0] in_ui,
    input  wire  [1:0] in_pre0,
    input  wire  [1:0] in_pre1,
    input  wire  [3:0] cfg_k_lock,
    input  wire  [3:0] cfg_k_loss,
    input  wire  [7:0] cfg_los_timeout,
    input  wire        cfg_msb_first,
    input  wire        cfg_parity_bd,
    output logic [1:0] state,
    output logic       locked,
    output logic       checkpoint,
    output logic       lost,
    output logic [1:0] pos_n,
    output logic [1:0] pos_ui,
    output logic [9:0] pos_cnt,
    output logic       byte_valid,
    output logic [5:0] byte_idx,
    output logic [7:0] byte_data,
    output logic       frame_end,
    output logic [1:0] frame_pre,
    output logic       frame_bmc_ok,
    output logic       frame_parity_ok,
    output logic [3:0] frame_bd
);
    // ---- Stage 1: edges, signal loss, preambles and checkpoints ----
    // Suffix 0 is the first UI of the cycle and 1 the second one
    logic       last_ui, have_last;
    logic       no_signal;   // no edge for cfg_los_timeout UIs, or none since reset
    logic [7:0] dark_left;   // UIs without an edge until then. Has no meaning after that.
    logic       v0, v1, same0, same1;  // same: no edge before this UI
    logic       dark0, dark1, hit0, hit1;
    logic [9:0] next_cnt;    // position of the next UI of stage 2
    logic       near_start;  // next_cnt was below 8 in the cycle before
    logic       v0_q, v1_q;  // v0 and v1 in stage 2
    logic [1:0] in_cnt;      // position of the next UI of stage 1, modulo 4: next_cnt and the
                             // UIs in stage 2, but from a register
    logic       at7, at6;    // the first or the second UI is at position 7, a checkpoint
    logic       last_try;    // the next checkpoint may complete the lock or the loss
    logic       jump;        // next_cnt does not simply count, so there is no checkpoint next

    always_comb begin
        v0    = in_n != 2'd0;
        v1    = in_n[1];
        same0 = !have_last || in_ui[0] == last_ui;
        same1 = in_ui[1] == in_ui[0];
        // The timeout is at least 2, so there is no loss right after an edge
        dark0 = v0 && same0 && (no_signal || dark_left == 8'd1);
        dark1 = v1 && same0 && same1 && (no_signal || dark_left == 8'd1 || dark_left == 8'd2);
        hit0  = in_pre0 != or25_pkg::PRE_NONE;
        hit1  = in_pre1 != or25_pkg::PRE_NONE;
        // near_start is late by a cycle. That does no harm: from position 0 to 4 it takes at
        // least 2 cycles, and position 8 or 9 does not look like 4 to 7.
        at7   = near_start && next_cnt[2] && in_cnt == 2'd3;
        at6   = near_start && next_cnt[2] && in_cnt == 2'd2;
    end

    logic [1:0] ui_q, check_pre;
    logic       edge0_q, edge1_q, hit0_q, hit1_q, dark0_q, dark1_q;
    logic       check;         // one of the UIs is a checkpoint
    logic       renew;         // a preamble is there that completes the lock or keeps it
    logic       gain0, gain1;  // this UI completes the lock
    logic       fail0, fail1;  // the preamble is missing, and that ends the search or the lock
    logic       done0, done1;  // this UI is the last one of a byte

    always_ff @(posedge clk) begin
        ui_q      <= in_ui;
        edge0_q   <= !same0;
        edge1_q   <= !same1;
        check_pre <= at7 ? in_pre0 : in_pre1;
        dark_left <= ((v0 && !same0) || (v1 && !same1) ? cfg_los_timeout : dark_left)
                     - {6'd0, v1 && same0 && same1, v1 ? !same0 && same1 : v0 && same0};
        if (rst) begin
            last_ui   <= 1'b0;
            have_last <= 1'b0;
            no_signal <= 1'b1;
            v0_q      <= 1'b0;
            v1_q      <= 1'b0;
            hit0_q    <= 1'b0;
            hit1_q    <= 1'b0;
            dark0_q   <= 1'b0;
            dark1_q   <= 1'b0;
            done0     <= 1'b0;
            done1     <= 1'b0;
        end else begin
            if (v0) begin
                last_ui   <= v1 ? in_ui[1] : in_ui[0];
                have_last <= 1'b1;
                no_signal <= v1 ? dark1 : dark0;
            end
            v0_q      <= v0;
            v1_q      <= v1;
            hit0_q    <= hit0;
            hit1_q    <= hit1;
            dark0_q   <= dark0;
            dark1_q   <= dark1;
            done0     <= next_cnt[3:2] == 2'd3 && in_cnt == 2'd3 && v0;
            done1     <= next_cnt[3:2] == 2'd3 && in_cnt == 2'd2 && v1;
        end
        // state[0] and last_try change only right after a checkpoint, so they are settled here
        if (rst || jump) begin
            check <= 1'b0;
            renew <= 1'b0;
            gain0 <= 1'b0;
            gain1 <= 1'b0;
            fail0 <= 1'b0;
            fail1 <= 1'b0;
        end else begin
            check <= (at7 && v0) || (at6 && v1);
            renew <= ((at7 && hit0) || (at6 && hit1)) && (state[0] || last_try);
            gain0 <= at7 && hit0 && last_try;
            gain1 <= at6 && hit1 && last_try;
            fail0 <= at7 && v0 && !hit0 && (!state[0] || last_try);
            fail1 <= at6 && v1 && !hit1 && (!state[0] || last_try);
        end
    end

    // ---- Stage 2: state machine ----
    // state[1] means that the frame position is known. state[0] then means locked.
    logic [3:0] tries_left;    // checkpoints until lock or loss
    logic       keep;          // the position is still known after the first UI
    logic       stop1;         // the second UI ends that
    logic       lock0, lock1;  // locked after each UI
    logic       here0, here1;  // this UI exists and the lock holds after it
    logic       known1;

    always_comb begin
        keep   = state[1] && !dark0_q && !fail0;
        stop1  = dark1_q || fail1;
        jump   = !keep || stop1;
        known1 = !dark1_q && (hit1_q || (!fail1 && (keep || (hit0_q && !dark0_q))));
        lock0  = keep && (state[0] || gain0);
        lock1  = keep && !stop1 && (state[0] || gain0 || gain1);
        here0  = v0_q && lock0;
        here1  = v1_q && lock1;
    end

    always_ff @(posedge clk) begin
        near_start <= next_cnt[9:3] == 7'd0;
        last_try   <= tries_left == 4'd1;
        // A search starts with a preamble that ends at position 7. Without a known position
        // next_cnt does not matter, so it need not wait for the preamble.
        if (keep) next_cnt <= next_cnt + {8'd0, v1_q, v0_q && !v1_q};
        else next_cnt <= {9'd4, hit0_q && !dark0_q && v1_q};
        in_cnt <= (keep ? in_cnt : {1'b0, hit0_q && !dark0_q && v1_q}) + {v1, v0 && !v1};
        if (!keep) tries_left <= cfg_k_lock;
        else if (check) tries_left <= renew ? cfg_k_loss : tries_left - 4'd1;
        if (rst) begin
            state      <= 2'd0;
            locked     <= 1'b0;
            lost       <= 1'b0;
            checkpoint <= 1'b0;
        end else begin
            state      <= {known1, known1 ? lock1 : !no_signal};
            locked     <= lock1;
            // The first UI can complete a lock that the second one ends
            lost       <= (state == 2'd3 || lock0) && !lock1;
            // At a checkpoint in the second UI, the lock after the cycle is the one that counts
            checkpoint <= check && (next_cnt[0] ? lock0 : lock1);
        end
    end

    // ---- Position ----
    always_ff @(posedge clk) begin
        if (rst || !(here0 || here1)) begin
            pos_n   <= 2'd0;
            pos_ui  <= 2'd0;
            pos_cnt <= 10'd0;
        end else begin
            pos_n   <= {here0 && here1, !(here0 && here1)};
            pos_ui  <= {here0 && here1 && ui_q[1], here0 ? ui_q[0] : ui_q[1]};
            // Without the first UI, the second one is the checkpoint at position 7
            pos_cnt <= {next_cnt[9:1], next_cnt[0] || !here0};
        end
    end

    // ---- Bits ----
    // Of two UIs, one has an odd position and completes a bit, which is 1 if it follows an edge.
    // The other one starts a bit and must follow an edge.
    logic odd_valid, bit_in, even_bad;
    logic first_byte, last_byte, byte_end;
    logic code_err, parity;

    always_comb begin
        odd_valid  = next_cnt[0] ? v0_q : v1_q;
        bit_in     = next_cnt[0] ? edge0_q : edge1_q;
        even_bad   = next_cnt[0] ? v1_q && !edge1_q : v0_q && !edge0_q;
        first_byte = next_cnt[9:4] == 6'd0;
        last_byte  = next_cnt[9:4] == 6'd63;
        // There is no checkpoint near the end of a byte, so only a dark signal can end the lock
        byte_end   = state == 2'd3 && !dark0_q && (done0 || (done1 && !dark1_q));
    end

    always_ff @(posedge clk) begin
        code_err <= check ? next_cnt[0] && even_bad : code_err || even_bad;
        if (check || (odd_valid && first_byte && next_cnt[3:1] == 3'd7 && !cfg_parity_bd))
            parity <= 1'b0;
        else if (odd_valid) parity <= parity ^ bit_in;
    end

    // ---- Bytes ----
    // The last bit goes to the output and to shift at the same time. With the first bit in bit 0,
    // the 4 bits of byte 0 enter at bit 3 and the status field enters one place higher, so that
    // it ends in bits 7 to 1.
    logic [8:0] shift, shift_next;
    logic [3:0] bd;
    logic [1:0] pre;

    always_comb begin
        if (cfg_msb_first) begin
            shift_next = {1'b0, shift[6:0], bit_in};
        end else begin
            shift_next    = {bit_in, bit_in, shift[7:1]};
            if (first_byte) begin
                shift_next[7] = 1'b0;
                shift_next[3] = bit_in;
            end
            if (last_byte) begin
                shift_next[7] = shift[8];
                shift_next[0] = bit_in;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (check) shift <= 9'd0;
        else if (odd_valid) shift <= shift_next;
        if (byte_end && first_byte) bd <= shift_next[3:0];
        if (check) pre <= check_pre;

        if (rst || !byte_end) begin
            byte_valid <= 1'b0;
            byte_idx   <= 6'd0;
            byte_data  <= 8'd0;
        end else begin
            byte_valid <= 1'b1;
            byte_idx   <= next_cnt[9:4];
            byte_data  <= shift_next[7:0];
        end
        if (rst || !(byte_end && last_byte)) begin
            frame_end       <= 1'b0;
            frame_pre       <= 2'd0;
            frame_bmc_ok    <= 1'b0;
            frame_parity_ok <= 1'b0;
            frame_bd        <= 4'd0;
        end else begin
            frame_end       <= 1'b1;
            frame_pre       <= pre;
            // With an even next_cnt, the UI before the last one is still to be counted
            frame_bmc_ok    <= !(code_err || (!next_cnt[0] && even_bad));
            frame_parity_ok <= !(code_err || (!next_cnt[0] && even_bad)) && parity == bit_in;
            frame_bd        <= bd;
        end
    end
endmodule

`default_nettype wire
