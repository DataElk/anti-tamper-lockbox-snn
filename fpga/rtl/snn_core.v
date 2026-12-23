`timescale 1ns / 1ps
`default_nettype none

// 6 16 4 lif snn core that skips silent channels so quiet windows finish fast
// matches the fixed point python ref bit for bit

module snn_core #(
    parameter WEIGHT_INIT_FILE = "weights.mem"
) (
    input  wire               clk,
    input  wire               rst_n,

    input  wire               mask_wr_en,
    input  wire        [6:0]  mask_wr_addr,
    input  wire        [5:0]  mask_wr_data,

    // tie low if weights are fixed at build time
    input  wire               w_wr_en,
    input  wire        [7:0]  w_wr_addr,
    input  wire signed [7:0]  w_wr_data,

    input  wire               start,
    output reg                busy,
    output reg                done,

    output reg         [7:0]  count0,
    output reg         [7:0]  count1,
    output reg         [7:0]  count2,
    output reg         [7:0]  count3,
    output reg         [7:0]  status,
    output reg         [31:0] cycle_count,
    output reg         [31:0] synapse_adds
);

    localparam [3:0] S_IDLE       = 4'd0;
    localparam [3:0] S_TICK_ADDR  = 4'd1;
    localparam [3:0] S_IH_SCAN    = 4'd2;
    localparam [3:0] S_IH_PIPE    = 4'd3;
    localparam [3:0] S_IH_FANOUT  = 4'd4;
    localparam [3:0] S_HID_COMMIT = 4'd5;
    localparam [3:0] S_HO_SCAN    = 4'd6;
    localparam [3:0] S_HO_PIPE    = 4'd7;
    localparam [3:0] S_HO_FANOUT  = 4'd8;
    localparam [3:0] S_OUT_COMMIT = 4'd9;
    localparam [3:0] S_FINALIZE   = 4'd10;

    // keep sync reads with no async reset so gowin infers bram
    reg        [5:0] mask_mem   [0:127];
    reg signed [7:0] weight_mem [0:159];

    reg        [5:0] cur_mask_rd;
    reg        [7:0] rom_addr;
    reg signed [7:0] rom_data;

    initial begin
        $readmemh(WEIGHT_INIT_FILE, weight_mem);
    end

    reg        [3:0]  state;
    reg        [6:0]  tick_idx;
    reg        [2:0]  i_idx;
    reg        [3:0]  h_idx;
    reg        [1:0]  o_idx;

    reg signed [15:0] v_hid   [0:15];
    reg signed [15:0] v_out   [0:3];
    reg signed [17:0] syn_hid [0:15];
    reg signed [17:0] syn_out [0:3];
    reg        [15:0] hid_spikes;

    integer k;

    always @(posedge clk) begin
        if (mask_wr_en) begin
            mask_mem[mask_wr_addr] <= mask_wr_data;
        end
        cur_mask_rd <= mask_mem[tick_idx];
    end

    always @(posedge clk) begin
        if (w_wr_en) begin
            weight_mem[w_wr_addr] <= w_wr_data;
        end
        rom_data <= weight_mem[rom_addr];
    end

    // leak rounds negative values toward zero so minus 1 decays to 0
    function signed [15:0] leak_s3;
        input signed [15:0] v;
        reg signed [20:0] v21;
        reg signed [20:0] u;
        reg signed [20:0] u_adj;
        reg signed [20:0] shifted;
        begin
            v21 = $signed({{5{v[15]}}, v});
            u   = (v21 <<< 3) - v21;
            if (u[20])
                u_adj = u + 21'sd7;
            else
                u_adj = u;
            shifted = u_adj >>> 3;
            leak_s3 = shifted[15:0];
        end
    endfunction

    function signed [15:0] leak_s4;
        input signed [15:0] v;
        reg signed [20:0] v21;
        reg signed [20:0] u;
        reg signed [20:0] u_adj;
        reg signed [20:0] shifted;
        begin
            v21 = $signed({{5{v[15]}}, v});
            u   = (v21 <<< 4) - v21;
            if (u[20])
                u_adj = u + 21'sd15;
            else
                u_adj = u;
            shifted = u_adj >>> 4;
            leak_s4 = shifted[15:0];
        end
    endfunction

    function signed [15:0] sat_int16;
        input signed [18:0] x;
        begin
            if (x > 19'sd32767)
                sat_int16 = 16'sd32767;
            else if (x < -19'sd32768)
                sat_int16 = $signed(16'h8000);
            else
                sat_int16 = $signed(x[15:0]);
        end
    endfunction

    wire signed [17:0] w_sext18     = $signed({{10{rom_data[7]}}, rom_data});
    wire               in_ih_fanout = (state == S_IH_FANOUT);
    wire signed [17:0] syn_acc_base = in_ih_fanout ? syn_hid[h_idx] : syn_out[o_idx];
    wire signed [17:0] syn_acc_next = syn_acc_base + w_sext18;

    wire               in_hid_commit = (state == S_HID_COMMIT);
    wire signed [15:0] commit_v_leak = in_hid_commit ? leak_s3(v_hid[h_idx])
                                                     : leak_s4(v_out[o_idx]);
    wire signed [17:0] commit_syn    = in_hid_commit ? syn_hid[h_idx]
                                                     : syn_out[o_idx];
    wire signed [18:0] v_sum19       = $signed({{3{commit_v_leak[15]}}, commit_v_leak}) +
                                       $signed({commit_syn[17], commit_syn});
    wire signed [15:0] v_sat16       = sat_int16(v_sum19);
    wire               v_fires       = (v_sat16 >= 16'sd64);

    wire        [2:0]  i_idx_next    = i_idx + 3'd1;
    wire        [3:0]  h_idx_next    = h_idx + 4'd1;
    wire        [3:0]  h_idx_pf2     = h_idx + 4'd2;
    wire        [1:0]  o_idx_next    = o_idx + 2'd1;
    wire        [1:0]  o_idx_pf2     = o_idx + 2'd2;

    wire               ih_rem_zero   = ((cur_mask_rd >> i_idx) == 6'd0);
    wire               ho_rem_zero   = ((hid_spikes >> h_idx) == 16'd0);

    wire [7:0] max01   = (count1 > count0) ? count1 : count0;
    wire [7:0] max23   = (count3 > count2) ? count3 : count2;
    wire [7:0] max_all = (max23  > max01)  ? max23  : max01;

    wire       m0      = (count0 == max_all);
    wire       m1      = (count1 == max_all);
    wire       m2      = (count2 == max_all);
    wire       m3      = (count3 == max_all);
    wire [2:0] win_sum = {2'b00, m0} + {2'b00, m1} + {2'b00, m2} + {2'b00, m3};

    wire [1:0] pred_class  = m0 ? 2'd0 : (m1 ? 2'd1 : (m2 ? 2'd2 : 2'd3));
    wire       zero_flag   = (max_all == 8'd0);
    wire       tie_flag    = (max_all != 8'd0) && (win_sum > 3'd1);
    wire       abstain     = zero_flag | tie_flag;
    wire       tamper_flag = (~abstain) && (pred_class[1] == 1'b1);
    wire [7:0] next_status = {1'b0, 1'b1, tamper_flag, tie_flag, zero_flag, abstain, pred_class};

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state        <= S_IDLE;
            busy         <= 1'b0;
            done         <= 1'b0;
            tick_idx     <= 7'd0;
            i_idx        <= 3'd0;
            h_idx        <= 4'd0;
            o_idx        <= 2'd0;
            rom_addr     <= 8'd0;
            hid_spikes   <= 16'd0;
            count0       <= 8'd0;
            count1       <= 8'd0;
            count2       <= 8'd0;
            count3       <= 8'd0;
            status       <= 8'd0;
            cycle_count  <= 32'd0;
            synapse_adds <= 32'd0;
            for (k = 0; k < 16; k = k + 1) begin
                v_hid[k]   <= 16'sd0;
                syn_hid[k] <= 18'sd0;
            end
            for (k = 0; k < 4; k = k + 1) begin
                v_out[k]   <= 16'sd0;
                syn_out[k] <= 18'sd0;
            end
        end else begin
            done <= 1'b0;

            if (state != S_IDLE) begin
                cycle_count <= cycle_count + 32'd1;
            end

            case (state)
                S_IDLE: begin
                    busy <= 1'b0;
                    if (start) begin
                        busy         <= 1'b1;
                        tick_idx     <= 7'd0;
                        i_idx        <= 3'd0;
                        h_idx        <= 4'd0;
                        o_idx        <= 2'd0;
                        hid_spikes   <= 16'd0;
                        count0       <= 8'd0;
                        count1       <= 8'd0;
                        count2       <= 8'd0;
                        count3       <= 8'd0;
                        status       <= 8'd0;
                        cycle_count  <= 32'd0;
                        synapse_adds <= 32'd0;
                        for (k = 0; k < 16; k = k + 1) begin
                            v_hid[k]   <= 16'sd0;
                            syn_hid[k] <= 18'sd0;
                        end
                        for (k = 0; k < 4; k = k + 1) begin
                            v_out[k]   <= 16'sd0;
                            syn_out[k] <= 18'sd0;
                        end
                        state <= S_TICK_ADDR;
                    end
                end

                S_TICK_ADDR: begin
                    hid_spikes <= 16'd0;
                    i_idx      <= 3'd0;
                    h_idx      <= 4'd0;
                    o_idx      <= 2'd0;
                    for (k = 0; k < 16; k = k + 1) begin
                        syn_hid[k] <= 18'sd0;
                    end
                    for (k = 0; k < 4; k = k + 1) begin
                        syn_out[k] <= 18'sd0;
                    end
                    state <= S_IH_SCAN;
                end

                // skip quiet input channels instead of reading their 16 weights
                S_IH_SCAN: begin
                    if (ih_rem_zero) begin
                        h_idx <= 4'd0;
                        state <= S_HID_COMMIT;
                    end else if (!cur_mask_rd[i_idx]) begin
                        i_idx <= i_idx_next;
                    end else begin
                        h_idx    <= 4'd0;
                        rom_addr <= {1'b0, i_idx, 4'd0};
                        state    <= S_IH_PIPE;
                    end
                end

                // prime the sync rom read for h 0 and ask for h 1
                S_IH_PIPE: begin
                    rom_addr <= {1'b0, i_idx, 4'd1};
                    h_idx    <= 4'd0;
                    state    <= S_IH_FANOUT;
                end

                S_IH_FANOUT: begin
                    syn_hid[h_idx] <= syn_acc_next;
                    synapse_adds   <= synapse_adds + 32'd1;

                    if (h_idx < 4'd14) begin
                        rom_addr <= {1'b0, i_idx, h_idx_pf2};
                    end

                    if (h_idx == 4'd15) begin
                        if (i_idx == 3'd5) begin
                            h_idx <= 4'd0;
                            state <= S_HID_COMMIT;
                        end else begin
                            i_idx <= i_idx_next;
                            state <= S_IH_SCAN;
                        end
                    end else begin
                        h_idx <= h_idx_next;
                    end
                end

                S_HID_COMMIT: begin
                    if (v_fires) begin
                        v_hid[h_idx]      <= 16'sd0;
                        hid_spikes[h_idx] <= 1'b1;
                    end else begin
                        v_hid[h_idx]      <= v_sat16;
                        hid_spikes[h_idx] <= 1'b0;
                    end

                    if (h_idx == 4'd15) begin
                        h_idx <= 4'd0;
                        state <= S_HO_SCAN;
                    end else begin
                        h_idx <= h_idx_next;
                    end
                end

                // same skip trick on hidden spikes in the same tick
                S_HO_SCAN: begin
                    if (ho_rem_zero) begin
                        o_idx <= 2'd0;
                        state <= S_OUT_COMMIT;
                    end else if (!hid_spikes[h_idx]) begin
                        h_idx <= h_idx_next;
                    end else begin
                        o_idx    <= 2'd0;
                        rom_addr <= 8'd96 + {2'b00, h_idx, 2'd0};
                        state    <= S_HO_PIPE;
                    end
                end

                S_HO_PIPE: begin
                    rom_addr <= 8'd96 + {2'b00, h_idx, 2'd1};
                    o_idx    <= 2'd0;
                    state    <= S_HO_FANOUT;
                end

                S_HO_FANOUT: begin
                    syn_out[o_idx] <= syn_acc_next;
                    synapse_adds   <= synapse_adds + 32'd1;

                    if (o_idx < 2'd2) begin
                        rom_addr <= 8'd96 + {2'b00, h_idx, o_idx_pf2};
                    end

                    if (o_idx == 2'd3) begin
                        if (h_idx == 4'd15) begin
                            o_idx <= 2'd0;
                            state <= S_OUT_COMMIT;
                        end else begin
                            h_idx <= h_idx_next;
                            state <= S_HO_SCAN;
                        end
                    end else begin
                        o_idx <= o_idx_next;
                    end
                end

                S_OUT_COMMIT: begin
                    if (v_fires) begin
                        v_out[o_idx] <= 16'sd0;
                        case (o_idx)
                            2'd0: count0 <= count0 + 8'd1;
                            2'd1: count1 <= count1 + 8'd1;
                            2'd2: count2 <= count2 + 8'd1;
                            2'd3: count3 <= count3 + 8'd1;
                        endcase
                    end else begin
                        v_out[o_idx] <= v_sat16;
                    end

                    if (o_idx == 2'd3) begin
                        if (tick_idx == 7'd127) begin
                            state <= S_FINALIZE;
                        end else begin
                            tick_idx <= tick_idx + 7'd1;
                            state    <= S_TICK_ADDR;
                        end
                    end else begin
                        o_idx <= o_idx_next;
                    end
                end

                S_FINALIZE: begin
                    status <= next_status;
                    busy   <= 1'b0;
                    done   <= 1'b1;
                    state  <= S_IDLE;
                end

                default: begin
                    state <= S_IDLE;
                    busy  <= 1'b0;
                end
            endcase
        end
    end

endmodule

`default_nettype wire
