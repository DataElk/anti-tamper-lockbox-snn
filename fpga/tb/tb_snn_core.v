`timescale 1ns / 1ps
`default_nettype none

// checks snn_core against the python vectors and confirms silent windows are faster

module tb_snn_core;

    localparam integer N_UNIT_VECS    = 102;
    localparam integer N_WINDOWS      = 24;
    localparam integer N_BANKS        = 5;
    localparam integer N_WEIGHTS      = 160;
    localparam integer T_WINDOW       = 128;
    localparam integer DENSE_MAC_MAX  = 128 * 160;
    localparam integer DENSE_CYC = 46209;

    reg clk;
    reg rst_n;

    reg               mask_wr_en;
    reg        [6:0]  mask_wr_addr;
    reg        [5:0]  mask_wr_data;

    reg               w_wr_en;
    reg        [7:0]  w_wr_addr;
    reg signed [7:0]  w_wr_data;

    reg               start;
    wire              busy;
    wire              done;

    wire       [7:0]  count0;
    wire       [7:0]  count1;
    wire       [7:0]  count2;
    wire       [7:0]  count3;
    wire       [7:0]  status;
    wire       [31:0] cycle_count;
    wire       [31:0] synapse_adds;

    snn_core #(
        .WEIGHT_INIT_FILE("fpga/tb/vectors/weights.mem")
    ) dut (
        .clk          (clk),
        .rst_n        (rst_n),
        .mask_wr_en   (mask_wr_en),
        .mask_wr_addr (mask_wr_addr),
        .mask_wr_data (mask_wr_data),
        .w_wr_en      (w_wr_en),
        .w_wr_addr    (w_wr_addr),
        .w_wr_data    (w_wr_data),
        .start        (start),
        .busy         (busy),
        .done         (done),
        .count0       (count0),
        .count1       (count1),
        .count2       (count2),
        .count3       (count3),
        .status       (status),
        .cycle_count  (cycle_count),
        .synapse_adds (synapse_adds)
    );

    reg [95:0] unit_vecs   [0:N_UNIT_VECS-1];
    reg [7:0]  weight_banks[0:(N_BANKS*N_WEIGHTS)-1];
    reg [7:0]  win_masks   [0:(N_WINDOWS*T_WINDOW)-1];
    reg [47:0] win_exp     [0:N_WINDOWS-1];
    reg [15:0] win_exp_vhid[0:(N_WINDOWS*16)-1];
    reg [15:0] win_exp_vout[0:(N_WINDOWS*4)-1];

    initial begin
        clk = 1'b0;
        forever #18.518 clk = ~clk;
    end

    integer u_idx;
    reg signed [15:0] u_vin;
    reg signed [17:0] u_syn;
    reg        [3:0]  u_ssel;
    reg signed [15:0] exp_vleak;
    reg signed [15:0] exp_vclamped;
    reg               exp_spike;
    reg signed [15:0] exp_vnext;

    reg signed [15:0] got_vleak;
    reg signed [18:0] got_vsum19;
    reg signed [15:0] got_vclamped;
    reg               got_spike;
    reg signed [15:0] got_vnext;

    integer w_idx;
    integer t_idx;
    integer idx;
    integer active_bank;
    integer req_bank;
    integer watchdog;
    integer total_errors;
    integer win_err;

    reg [7:0] exp_c0, exp_c1, exp_c2, exp_c3, exp_status;
    reg signed [15:0] exp_vh, exp_vo;
    reg [31:0] exp_cycles;
    reg [31:0] exp_syn_adds;

    integer zero_cyc, zero_adds;
    integer sparse_cyc, sparse_adds;
    integer dense_cyc,  dense_adds;
    integer max_cyc, max_adds;

    // mirror of core timing to verify cycle_count and synapse_adds
    task calc_schedule;
        input  integer win_i;
        input  integer bank_i;
        output [31:0]  out_cycles;
        output [31:0]  out_syn_adds;

        reg signed [15:0] ref_vhid [0:15];
        reg signed [15:0] ref_vout [0:3];
        reg signed [17:0] syn_h;
        reg signed [17:0] syn_o;
        reg signed [7:0]  w_b;
        reg signed [15:0] vl;
        reg signed [18:0] vs19;
        reg signed [15:0] vsat;
        reg        [5:0]  m;
        reg        [15:0] h_spk;
        integer t, i, h, o;
        integer cyc, adds;
        begin
            for (h = 0; h < 16; h = h + 1) ref_vhid[h] = 16'sd0;
            for (o = 0; o < 4;  o = o + 1) ref_vout[o] = 16'sd0;
            cyc  = 0;
            adds = 0;

            for (t = 0; t < T_WINDOW; t = t + 1) begin
                m = win_masks[win_i * T_WINDOW + t][5:0];
                cyc = cyc + 1;

                i = 0;
                while ((i < 6) && ((m >> i) != 6'd0)) begin
                    if (!m[i]) begin
                        cyc = cyc + 1;
                        i   = i + 1;
                    end else begin
                        cyc  = cyc + 18;
                        adds = adds + 16;
                        i    = i + 1;
                    end
                end
                if (i < 6) begin
                    cyc = cyc + 1;
                end

                h_spk = 16'd0;
                for (h = 0; h < 16; h = h + 1) begin
                    syn_h = 18'sd0;
                    for (i = 0; i < 6; i = i + 1) begin
                        if (m[i]) begin
                            w_b   = $signed(weight_banks[bank_i * N_WEIGHTS + i * 16 + h]);
                            syn_h = syn_h + $signed({{10{w_b[7]}}, w_b});
                        end
                    end
                    vl   = dut.leak_s3(ref_vhid[h]);
                    vs19 = $signed({{3{vl[15]}}, vl}) + $signed({syn_h[17], syn_h});
                    vsat = dut.sat_int16(vs19);
                    if (vsat >= 16'sd64) begin
                        ref_vhid[h] = 16'sd0;
                        h_spk[h]    = 1'b1;
                    end else begin
                        ref_vhid[h] = vsat;
                    end
                end
                cyc = cyc + 16;

                h = 0;
                while ((h < 16) && ((h_spk >> h) != 16'd0)) begin
                    if (!h_spk[h]) begin
                        cyc = cyc + 1;
                        h   = h + 1;
                    end else begin
                        cyc  = cyc + 6;
                        adds = adds + 4;
                        h    = h + 1;
                    end
                end
                if (h < 16) begin
                    cyc = cyc + 1;
                end

                for (o = 0; o < 4; o = o + 1) begin
                    syn_o = 18'sd0;
                    for (h = 0; h < 16; h = h + 1) begin
                        if (h_spk[h]) begin
                            w_b   = $signed(weight_banks[bank_i * N_WEIGHTS + 96 + h * 4 + o]);
                            syn_o = syn_o + $signed({{10{w_b[7]}}, w_b});
                        end
                    end
                    vl   = dut.leak_s4(ref_vout[o]);
                    vs19 = $signed({{3{vl[15]}}, vl}) + $signed({syn_o[17], syn_o});
                    vsat = dut.sat_int16(vs19);
                    if (vsat >= 16'sd64) begin
                        ref_vout[o] = 16'sd0;
                    end else begin
                        ref_vout[o] = vsat;
                    end
                end
                cyc = cyc + 4;
            end

            cyc          = cyc + 1;
            out_cycles   = cyc[31:0];
            out_syn_adds = adds[31:0];
        end
    endtask

    initial begin
        $readmemh("fpga/tb/vectors/lif_tests.mem",    unit_vecs);
        $readmemh("fpga/tb/vectors/banks.mem",        weight_banks);
        $readmemh("fpga/tb/vectors/masks.mem",        win_masks);
        $readmemh("fpga/tb/vectors/expected.mem",     win_exp);
        $readmemh("fpga/tb/vectors/expected_hid.mem", win_exp_vhid);
        $readmemh("fpga/tb/vectors/expected_out.mem", win_exp_vout);

        rst_n          = 1'b0;
        mask_wr_en     = 1'b0;
        mask_wr_addr   = 7'd0;
        mask_wr_data   = 6'd0;
        w_wr_en        = 1'b0;
        w_wr_addr      = 8'd0;
        w_wr_data      = 8'sd0;
        start          = 1'b0;
        total_errors   = 0;
        active_bank    = 0;
        zero_cyc = 0;
        zero_adds   = 0;
        sparse_cyc  = 0;
        sparse_adds  = 0;
        dense_cyc   = 0;
        dense_adds   = 0;
        max_cyc  = 0;
        max_adds    = 0;

        repeat (4) @(posedge clk);
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        $display("========================================================================");
        $display("[TB] Phase 1: Checking %0d unit LIF datapath vectors...", N_UNIT_VECS);
        for (u_idx = 0; u_idx < N_UNIT_VECS; u_idx = u_idx + 1) begin
            u_vin        = $signed(unit_vecs[u_idx][95:80]);
            u_syn        = $signed(unit_vecs[u_idx][77:60]);
            u_ssel       = unit_vecs[u_idx][59:56];
            exp_vleak    = $signed(unit_vecs[u_idx][55:40]);
            exp_vclamped = $signed(unit_vecs[u_idx][39:24]);
            exp_spike    = unit_vecs[u_idx][16];
            exp_vnext    = $signed(unit_vecs[u_idx][15:0]);

            if (u_ssel == 4'd0)
                got_vleak = dut.leak_s3(u_vin);
            else
                got_vleak = dut.leak_s4(u_vin);

            got_vsum19   = $signed({{3{got_vleak[15]}}, got_vleak}) + $signed({u_syn[17], u_syn});
            got_vclamped = dut.sat_int16(got_vsum19);
            got_spike    = (got_vclamped >= 16'sd64) ? 1'b1 : 1'b0;
            got_vnext    = got_spike ? 16'sd0 : got_vclamped;

            if ((got_vleak !== exp_vleak) ||
                (got_vclamped !== exp_vclamped) ||
                (got_spike !== exp_spike) ||
                (got_vnext !== exp_vnext)) begin
                $display("[FAIL] Unit vec %0d (v=%0d, syn=%0d, s_sel=%0d): got (leak=%0d, clamp=%0d, spk=%0b, next=%0d) != exp (%0d, %0d, %0b, %0d)",
                         u_idx, u_vin, u_syn, u_ssel,
                         got_vleak, got_vclamped, got_spike, got_vnext,
                         exp_vleak, exp_vclamped, exp_spike, exp_vnext);
                total_errors = total_errors + 1;
            end
        end
        if (total_errors == 0) begin
            $display("[PASS] Phase 1: All %0d/%0d unit LIF datapath vectors matched bit-for-bit.",
                     N_UNIT_VECS, N_UNIT_VECS);
        end

        $display("========================================================================");
        $display("[TB] Phase 2: Running %0d full 128-tick windows (event-skipping schedule)...", N_WINDOWS);

        for (w_idx = 0; w_idx < N_WINDOWS; w_idx = w_idx + 1) begin
            req_bank   = win_exp[w_idx][47:40];
            exp_c0     = win_exp[w_idx][39:32];
            exp_c1     = win_exp[w_idx][31:24];
            exp_c2     = win_exp[w_idx][23:16];
            exp_c3     = win_exp[w_idx][15:8];
            exp_status = win_exp[w_idx][7:0];
            win_err    = 0;

            calc_schedule(w_idx, req_bank, exp_cycles, exp_syn_adds);

            if (req_bank != active_bank) begin
                for (idx = 0; idx < N_WEIGHTS; idx = idx + 1) begin
                    @(posedge clk);
                    w_wr_en   <= 1'b1;
                    w_wr_addr <= idx[7:0];
                    w_wr_data <= $signed(weight_banks[req_bank * N_WEIGHTS + idx]);
                end
                @(posedge clk);
                w_wr_en <= 1'b0;
                active_bank = req_bank;
            end

            for (t_idx = 0; t_idx < T_WINDOW; t_idx = t_idx + 1) begin
                @(posedge clk);
                mask_wr_en   <= 1'b1;
                mask_wr_addr <= t_idx[6:0];
                mask_wr_data <= win_masks[w_idx * T_WINDOW + t_idx][5:0];
            end
            @(posedge clk);
            mask_wr_en <= 1'b0;

            @(posedge clk);
            start <= 1'b1;
            @(posedge clk);
            start <= 1'b0;

            watchdog = 0;
            while (!done && watchdog < 60000) begin
                @(posedge clk);
                #1;
                watchdog = watchdog + 1;
            end

            if (!done) begin
                $display("[FAIL] Window %02d timed out waiting for done!", w_idx);
                $display("[FAILURE] Simulation aborted due to timeout.");
                $finish;
            end

            if ((count0 !== exp_c0) || (count1 !== exp_c1) ||
                (count2 !== exp_c2) || (count3 !== exp_c3) ||
                (status !== exp_status) ||
                (cycle_count !== exp_cycles) || (cycle_count !== watchdog[31:0]) ||
                (synapse_adds !== exp_syn_adds)) begin
                $display("[FAIL] Win %02d (Bank %0d): got counts=[%0d,%0d,%0d,%0d] st=0x%02x cyc=%0d adds=%0d | exp counts=[%0d,%0d,%0d,%0d] st=0x%02x cyc=%0d adds=%0d",
                         w_idx, req_bank, count0, count1, count2, count3, status, cycle_count, synapse_adds,
                         exp_c0, exp_c1, exp_c2, exp_c3, exp_status, exp_cycles, exp_syn_adds);
                win_err = win_err + 1;
            end

            for (idx = 0; idx < 16; idx = idx + 1) begin
                exp_vh = $signed(win_exp_vhid[w_idx * 16 + idx]);
                if (dut.v_hid[idx] !== exp_vh) begin
                    $display("[FAIL] Win %02d v_hid[%0d]: got %0d != exp %0d",
                             w_idx, idx, dut.v_hid[idx], exp_vh);
                    win_err = win_err + 1;
                end
            end

            for (idx = 0; idx < 4; idx = idx + 1) begin
                exp_vo = $signed(win_exp_vout[w_idx * 4 + idx]);
                if (dut.v_out[idx] !== exp_vo) begin
                    $display("[FAIL] Win %02d v_out[%0d]: got %0d != exp %0d",
                             w_idx, idx, dut.v_out[idx], exp_vo);
                    win_err = win_err + 1;
                end
            end

            if (w_idx == 0) begin
                zero_cyc = cycle_count;
                zero_adds   = synapse_adds;
            end
            if ((w_idx >= 15) && (w_idx <= 18)) begin
                sparse_cyc = sparse_cyc + cycle_count;
                sparse_adds = sparse_adds + synapse_adds;
            end
            if ((w_idx >= 19) && (w_idx <= 22)) begin
                dense_cyc = dense_cyc + cycle_count;
                dense_adds = dense_adds + synapse_adds;
            end
            if (cycle_count > max_cyc) max_cyc = cycle_count;
            if (synapse_adds > max_adds)  max_adds   = synapse_adds;

            if (win_err == 0) begin
                $display("[PASS] Win %02d (B%0d) | counts=[%3d,%3d,%3d,%3d] | st=0x%02x | cycles=%5d | syn_adds=%5d / %0d",
                         w_idx, req_bank, count0, count1, count2, count3, status,
                         cycle_count, synapse_adds, DENSE_MAC_MAX);
            end else begin
                total_errors = total_errors + win_err;
            end
        end

        $display("========================================================================");
        $display("[PERF] Event-Skipping Sparsity Summary (@ 27.000 MHz, vs %0d cyc / %0d MAC baseline):",
                 DENSE_CYC, DENSE_MAC_MAX);
        $display("       All-Zero (W00)        : %5d cycles (0.%03d ms), %5d synapse_adds",
                 zero_cyc, (zero_cyc * 1000) / 27000, zero_adds);
        $display("       Random Sparse Avg(W15-18): %5d cycles (0.%03d ms), %5d synapse_adds",
                 sparse_cyc / 4, ((sparse_cyc / 4) * 1000) / 27000, sparse_adds / 4);
        $display("       Random Dense  Avg(W19-22): %5d cycles (0.%03d ms), %5d synapse_adds",
                 dense_cyc / 4, ((dense_cyc / 4) * 1000) / 27000, dense_adds / 4);
        $display("       Peak Window   (Max)   : %5d cycles (0.%03d ms), %5d synapse_adds",
                 max_cyc, (max_cyc * 1000) / 27000, max_adds);

        if ((zero_adds != 0) || (zero_cyc != 2945) ||
            ((sparse_cyc * 2) >= dense_cyc) ||
            ((sparse_adds * 4) >= dense_adds)) begin
            $display("[FAIL] Sparsity scaling check failed!");
            total_errors = total_errors + 1;
        end

        $display("========================================================================");
        if (total_errors == 0) begin
            $display("[SUCCESS] 100%% BIT-EXACT MATCH: %0d unit vectors + %0d x 128-tick windows verified.",
                     N_UNIT_VECS, N_WINDOWS);
        end else begin
            $display("[FAILURE] Total mismatches detected: %0d", total_errors);
        end
        $finish;
    end

endmodule

`default_nettype wire
