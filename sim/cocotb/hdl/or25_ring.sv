// SPDX-License-Identifier: Apache-2.0
// Two boards with or25_top on one ring. For simulation only. sim/cocotb/test_top_tx.py switches the
// receivers of both boards to a forced level, and the fibres here give this level.
`default_nettype none

// The light at the end of a fibre, and the status pin of the receiver there
module or25_fibre (
    input  wire  from_tx,
    output logic level,
    output logic status
);
    logic plugged = 1'b0;
    real  delay = 100.0;  // ns
    real  last_edge = 0.0;
    logic late = 1'b0;

    initial begin
        level  = 1'b0;
        status = 1'b1;
    end
    always @(from_tx) late <= #(delay) from_tx;
    always @(late or plugged) level = plugged && late === 1'b1;
    always @(level) begin
        last_edge = $realtime;
        status    = 1'b0;
    end
    always begin
        #1000;
        if ($realtime - last_edge > 5000.0) status = 1'b1;
    end
endmodule

module or25_ring;
    or25_board #(.ALLOW_TX(1)) a ();
    or25_board #(.ALLOW_TX(1)) b ();

    wire a_level, a_status, b_level, b_status;
    or25_fibre to_a (.from_tx(b.fot_tx), .level(a_level), .status(a_status));
    or25_fibre to_b (.from_tx(a.fot_tx), .level(b_level), .status(b_status));

    always @(a_level) a.rx_level = a_level;
    always @(b_level) b.rx_level = b_level;
    always @(a_status) a.status_level = a_status;
    always @(b_status) b.status_level = b_status;
endmodule

`default_nettype wire
