// SPDX-License-Identifier: Apache-2.0
// Clock and data recovery from 4 samples per UI, specs/gateware.md section 2.1.
// Everything that depends only on the samples is worked out for all four phases in stage A.
// Stage B then holds the values for the current phase, and the decision loop closes there in
// one cycle.
`default_nettype none

(* keep_hierarchy *)  // specs/gateware.md section 3.4
module or25_cdr (
    input  wire        clk,
    input  wire        rst,
    input  wire  [3:0] rx_q,
    input  wire  [4:0] cfg_n_cdr,
    input  wire  [4:0] cfg_n_viol,
    output logic [1:0] ui_n,
    output logic [1:0] ui,
    output logic       early,
    output logic       late,
    output logic       jog
);
    // Settings change only in reset, so registered copies are always in time
    logic [4:0] acc_near_hi, acc_near_lo;  // one vote before the last value without a step
    logic [4:0] viol_room, viol_room_less1;
    always_ff @(posedge clk) begin
        acc_near_hi     <= cfg_n_cdr - 5'd2;
        acc_near_lo     <= 5'd2 - cfg_n_cdr;
        viol_room       <= cfg_n_viol - 5'd1;
        viol_room_less1 <= cfg_n_viol - 5'd2;
    end

    // ---- Stage A: edges and votes for all phases ----
    // Bit i of the vectors belongs to sample i or phase i
    logic [3:0] s, e, vote_late, vote_early;
    logic       s_prev;
    logic [3:0] a_s, a_late, a_early;
    logic       a_wrap_same, a_edge, a_valid;
    logic [2:0] edge_hist;

    always_comb begin
        s          = {rx_q[0], rx_q[1], rx_q[2], rx_q[3]};
        s_prev     = a_valid ? a_s[3] : s[0];
        e          = s ^ {s[2:0], s_prev};
        vote_late  = e & ~{e[0], e[3:1]};
        vote_early = ~e & {e[0], e[3:1]};
    end

    always_ff @(posedge clk) begin
        a_s         <= s;
        a_wrap_same <= s_prev == s[3];
        if (rst) begin
            a_late    <= 4'd0;
            a_early   <= 4'd0;
            a_edge    <= 1'b0;
            a_valid   <= 1'b0;
            edge_hist <= 3'd0;
        end else begin
            a_late    <= vote_late;
            a_early   <= vote_early;
            a_edge    <= |e;
            a_valid   <= 1'b1;
            edge_hist <= {edge_hist[1:0], a_edge};
        end
    end

    // ---- Stage B: the decision for one cycle ----
    logic b_nom, b_next;     // samples at the phase and one later
    logic b_late, b_early;   // vote at the phase
    logic b_s3, b_wrap_same, b_recent, b_valid;

    logic [1:0] phase;
    logic       hold;
    logic [1:0] jog_left;
    logic       idle, moving;      // jog_left is 0 or not, and hold is 0
    logic [4:0] acc;
    logic       acc_hi, acc_lo;    // acc is one vote away from a step
    logic       last_ui, seen_ui;
    logic       long_run;          // the last two UIs were equal
    logic       lim1, lim2;        // violations missing to a jog: 1 or 2
    logic       clean63;           // one clean UI missing to a clear

    logic free, jogging, step_early, step_late, step_up, none, two;
    logic ui0, same, viol0, viol1, jog_next;

    always_comb begin
        // jog doubles as "two steps left", so its state needs no write in the cycle before
        free       = idle && !jog;
        jogging    = moving || (jog && !hold);
        step_early = free && acc_lo && b_early;
        step_late  = free && acc_hi && b_late;
        step_up    = step_late || jogging;
        none       = !b_valid || (step_up && phase == 2'd3);
        two        = step_early && phase == 2'd0;

        // A step follows from a vote, and that vote says that the samples before and after the
        // move are equal. Only a jog can therefore change the value of the (first) UI.
        ui0  = jogging ? b_next : b_nom;
        same = ui0 == last_ui;

        // two implies an edge in this cycle, so viol1 need not look at b_recent
        viol0    = same && long_run && b_recent && !none;
        viol1    = same && two && b_wrap_same;
        jog_next = same && ((long_run && b_recent && !none && lim1) ||
                            (two && b_wrap_same && (long_run ? lim2 : lim1 && !clean63)));
    end

    // The next stage B values for all three moves, selected late
    logic [1:0] up, up2, down;
    always_comb begin
        up   = phase + 2'd1;
        up2  = phase + 2'd2;
        down = phase - 2'd1;
    end

    always_ff @(posedge clk) begin
        b_nom       <= step_up ? a_s[up] : step_early ? a_s[down] : a_s[phase];
        b_next      <= step_up ? a_s[up2] : step_early ? a_s[phase] : a_s[up];
        b_s3        <= a_s[3];
        b_wrap_same <= a_wrap_same;
        if (rst) begin
            b_late   <= 1'b0;
            b_early  <= 1'b0;
            b_recent <= 1'b0;
            b_valid  <= 1'b0;
        end else begin
            b_late   <= step_up ? a_late[up] : step_early ? a_late[down] : a_late[phase];
            b_early  <= step_up ? a_early[up] : step_early ? a_early[down] : a_early[phase];
            b_recent <= a_edge || (edge_hist != 3'd0);
            b_valid  <= a_valid;
        end
    end

    // ---- Phase and phase filter ----
    logic [4:0] acc_sum;
    always_comb acc_sum = acc + {{4{b_early}}, b_early || b_late};

    // idle and moving are looked ahead, so that the decision loop is short
    logic       hold_next;
    logic [1:0] jog_left_next;
    always_comb begin
        hold_next = step_up && phase == 2'd3;
        if (jog) jog_left_next = hold ? 2'd2 : 2'd1;
        else if (moving) jog_left_next = jog_left - 2'd1;
        else jog_left_next = jog_left;
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase    <= 2'd2;
            hold     <= 1'b0;
            jog_left <= 2'd0;
            idle     <= 1'b1;
            moving   <= 1'b0;
            acc      <= 5'd0;
            acc_hi   <= 1'b0;
            acc_lo   <= 1'b0;
        end else begin
            phase <= step_up ? up : step_early ? down : phase;
            hold     <= hold_next;
            jog_left <= jog_left_next;
            idle     <= !hold_next && jog_left_next == 2'd0;
            moving   <= !hold_next && jog_left_next != 2'd0;

            // Clearing in the cycle after the detector acted is in time: acc is not used then
            if (jog) begin
                acc    <= 5'd0;
                acc_hi <= 1'b0;
                acc_lo <= 1'b0;
            end else if (free) begin
                acc    <= (step_early || step_late) ? 5'd0 : acc_sum;
                acc_hi <= b_late ? acc == acc_near_hi : acc_hi && !b_early;
                acc_lo <= b_early ? acc == acc_near_lo : acc_lo && !b_late;
            end
        end
    end

    // ---- Wrong-phase detector ----
    // Its counters run one cycle behind, on registered events. The lim and clean63 signals
    // look ahead over the event that is not counted yet.
    logic       ev_viol1, ev_viol2;    // one or two violations
    logic       ev_clean0, ev_clean1;  // clean first or second UI
    logic       ev_second_viol;
    logic [5:0] clean_cnt, clean_sum;
    logic [4:0] viol_left;             // violations that still fit before the one that jogs
    logic       left0, left1, left2;   // viol_left is 0, 1 or 2
    logic       clean_at61, clean_at62, clean_at63;
    logic       clean_wrap, viol_wrap, wrap_to_one, any_viol;

    always_comb begin
        any_viol   = ev_viol1 || ev_viol2;
        clean_wrap = ev_clean0 && (clean_at63 || (ev_clean1 && clean_at62));
        viol_wrap  = (left0 && any_viol) || (left1 && ev_viol2);
        // The counter restarts with the second UI of the cycle
        wrap_to_one = clean_wrap ? ev_second_viol : left0 && ev_viol2;

        lim1    = !clean_wrap && (ev_viol2 ? left2 : ev_viol1 ? left1 : left0);
        lim2    = !clean_wrap && (ev_viol2 ? viol_left == 5'd3 : ev_viol1 ? left2 : left1);
        clean63 = !any_viol && (ev_clean1 ? clean_at61 : ev_clean0 ? clean_at62 : clean_at63);

        clean_sum = clean_cnt + {5'd0, ev_clean0} + {5'd0, ev_clean1};
        if (any_viol) clean_sum = {5'd0, ev_clean1};
    end

    always_ff @(posedge clk) begin
        // Written as gates, not as "if (!none)": a clock enable would arrive too late
        last_ui <= (none && last_ui) || (!none && (two ? b_s3 : ui0));
        if (rst) begin
            seen_ui        <= 1'b0;
            long_run       <= 1'b0;
            ev_viol1       <= 1'b0;
            ev_viol2       <= 1'b0;
            ev_clean0      <= 1'b0;
            ev_clean1      <= 1'b0;
            ev_second_viol <= 1'b0;
            clean_cnt      <= 6'd0;
            clean_at61     <= 1'b0;
            clean_at62     <= 1'b0;
            clean_at63     <= 1'b0;
            viol_left      <= cfg_n_viol - 5'd1;
            left0          <= 1'b0;
            left1          <= 1'b0;
            left2          <= 1'b0;
        end else begin
            seen_ui <= seen_ui || b_valid;
            long_run <= (none && long_run) ||
                        (!none && (two ? b_wrap_same : same && seen_ui));

            ev_viol1       <= viol0 != viol1;
            ev_viol2       <= viol0 && viol1;
            ev_clean0      <= !none && !viol0;
            ev_clean1      <= two && !viol1;
            ev_second_viol <= viol1;

            clean_cnt  <= clean_sum;
            clean_at61 <= clean_sum == 6'd61;
            clean_at62 <= clean_sum == 6'd62;
            clean_at63 <= clean_sum == 6'd63;

            viol_left <= (clean_wrap || viol_wrap) ? (wrap_to_one ? viol_room_less1 : viol_room)
                                                   : viol_left - {3'd0, ev_viol2, ev_viol1};
            left0 <= lim1;
            left1 <= lim2;
            left2 <= !clean_wrap && (ev_viol2 ? viol_left == 5'd4
                                              : viol_left == {4'd1, ev_viol1});
        end
    end

    // ---- Outputs ----
    always_ff @(posedge clk) begin
        if (rst) begin
            ui_n  <= 2'd0;
            ui    <= 2'd0;
            early <= 1'b0;
            late  <= 1'b0;
            jog   <= 1'b0;
        end else begin
            ui_n  <= {two, !none && !two};
            ui    <= {two && b_s3, !none && ui0};
            early <= step_early;
            late  <= step_late;
            jog   <= jog_next;
        end
    end
endmodule

`default_nettype wire
