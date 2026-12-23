`timescale 1ns / 1ps
`default_nettype none

// tang nano 9k uart wrapper around snn_core
// 0xaa 0x55 runs a window 0xaa 0x56 reads stats 0xaa 0x57 loads weights

module uart_rx_8n1 #(
    parameter integer CLKS_PER_BIT = 234 // 27 mhz divided by 115200 baud
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       rx_pin,
    output reg  [7:0] rx_byte,
    output reg        rx_valid,
    output reg        rx_frame_err
);
    localparam integer HALF_CLKS = CLKS_PER_BIT / 2;

    localparam [1:0] R_IDLE  = 2'd0;
    localparam [1:0] R_START = 2'd1;
    localparam [1:0] R_DATA  = 2'd2;
    localparam [1:0] R_STOP  = 2'd3;

    // sync async rx pin with two flip flops
    reg rx_s0, rx_s1;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_s0 <= 1'b1;
            rx_s1 <= 1'b1;
        end else begin
            rx_s0 <= rx_pin;
            rx_s1 <= rx_s0;
        end
    end

    reg [1:0]  state;
    reg [15:0] clk_cnt;
    reg [2:0]  bit_idx;
    reg [7:0]  shreg;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state        <= R_IDLE;
            clk_cnt      <= 16'd0;
            bit_idx      <= 3'd0;
            shreg        <= 8'd0;
            rx_byte      <= 8'd0;
            rx_valid     <= 1'b0;
            rx_frame_err <= 1'b0;
        end else begin
            rx_valid     <= 1'b0;
            rx_frame_err <= 1'b0;

            case (state)
                R_IDLE: begin
                    clk_cnt <= 16'd0;
                    bit_idx <= 3'd0;
                    if (rx_s1 == 1'b0) begin
                        state <= R_START;
                    end
                end

                // double check start bit halfway in to skip glitches
                R_START: begin
                    if (clk_cnt == HALF_CLKS[15:0] - 16'd1) begin
                        clk_cnt <= 16'd0;
                        if (rx_s1 == 1'b0) begin
                            state <= R_DATA;
                        end else begin
                            state <= R_IDLE;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                R_DATA: begin
                    if (clk_cnt == CLKS_PER_BIT[15:0] - 16'd1) begin
                        clk_cnt        <= 16'd0;
                        shreg[bit_idx] <= rx_s1;
                        if (bit_idx == 3'd7) begin
                            state <= R_STOP;
                        end else begin
                            bit_idx <= bit_idx + 3'd1;
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                R_STOP: begin
                    if (clk_cnt == CLKS_PER_BIT[15:0] - 16'd1) begin
                        clk_cnt <= 16'd0;
                        rx_byte <= shreg;
                        if (rx_s1 == 1'b1) begin
                            rx_valid <= 1'b1;
                        end else begin
                            rx_frame_err <= 1'b1;
                        end
                        state <= R_IDLE;
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                default: state <= R_IDLE;
            endcase
        end
    end
endmodule


module uart_tx_8n1 #(
    parameter integer CLKS_PER_BIT = 234
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       tx_start,
    input  wire [7:0] tx_byte,
    output reg        tx_busy,
    output reg        tx_pin
);
    localparam [1:0] T_IDLE  = 2'd0;
    localparam [1:0] T_START = 2'd1;
    localparam [1:0] T_DATA  = 2'd2;
    localparam [1:0] T_STOP  = 2'd3;

    reg [1:0]  state;
    reg [15:0] clk_cnt;
    reg [2:0]  bit_idx;
    reg [7:0]  shreg;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state   <= T_IDLE;
            clk_cnt <= 16'd0;
            bit_idx <= 3'd0;
            shreg   <= 8'd0;
            tx_busy <= 1'b0;
            tx_pin  <= 1'b1;
        end else begin
            case (state)
                T_IDLE: begin
                    tx_pin  <= 1'b1;
                    clk_cnt <= 16'd0;
                    bit_idx <= 3'd0;
                    if (tx_start) begin
                        shreg   <= tx_byte;
                        tx_busy <= 1'b1;
                        tx_pin  <= 1'b0;
                        state   <= T_START;
                    end else begin
                        tx_busy <= 1'b0;
                    end
                end

                T_START: begin
                    tx_pin <= 1'b0;
                    if (clk_cnt == CLKS_PER_BIT[15:0] - 16'd1) begin
                        clk_cnt <= 16'd0;
                        tx_pin  <= shreg[0];
                        state   <= T_DATA;
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                T_DATA: begin
                    tx_pin <= shreg[bit_idx];
                    if (clk_cnt == CLKS_PER_BIT[15:0] - 16'd1) begin
                        clk_cnt <= 16'd0;
                        if (bit_idx == 3'd7) begin
                            tx_pin <= 1'b1;
                            state  <= T_STOP;
                        end else begin
                            bit_idx <= bit_idx + 3'd1;
                            tx_pin  <= shreg[bit_idx + 3'd1];
                        end
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                T_STOP: begin
                    tx_pin <= 1'b1;
                    if (clk_cnt == CLKS_PER_BIT[15:0] - 16'd1) begin
                        clk_cnt <= 16'd0;
                        tx_busy <= 1'b0;
                        state   <= T_IDLE;
                    end else begin
                        clk_cnt <= clk_cnt + 16'd1;
                    end
                end

                default: begin
                    state   <= T_IDLE;
                    tx_busy <= 1'b0;
                    tx_pin  <= 1'b1;
                end
            endcase
        end
    end
endmodule


module tang_top #(
    parameter integer CLK_HZ           = 27_000_000,
    parameter integer BAUD             = 115_200,
    parameter integer RX_TIMEOUT_CLKS  = 1_350_000, // 50 ms gap resets parser
    parameter         WEIGHT_INIT_FILE = "weights.mem"
) (
    input  wire       clk,
    input  wire       btn_rst_n,
    input  wire       uart_rx,
    output wire       uart_tx,
    output wire [5:0] led_n
);

    localparam integer CLKS_PER_BIT = CLK_HZ / BAUD;

    reg btn_s0 = 1'b1;
    reg btn_s1 = 1'b1;
    reg [7:0] por_cnt = 8'd0;

    always @(posedge clk) begin
        btn_s0 <= btn_rst_n;
        btn_s1 <= btn_s0;
        if (!btn_s1) begin
            por_cnt <= 8'd0;
        end else if (por_cnt != 8'hFF) begin
            por_cnt <= por_cnt + 8'd1;
        end
    end

    wire rst_n = (por_cnt == 8'hFF);

    wire [7:0] rx_byte;
    wire       rx_valid;
    wire       rx_frame_err;

    reg        tx_start;
    reg  [7:0] tx_byte;
    wire       tx_busy;

    uart_rx_8n1 #(
        .CLKS_PER_BIT(CLKS_PER_BIT)
    ) u_rx (
        .clk          (clk),
        .rst_n        (rst_n),
        .rx_pin       (uart_rx),
        .rx_byte      (rx_byte),
        .rx_valid     (rx_valid),
        .rx_frame_err (rx_frame_err)
    );

    uart_tx_8n1 #(
        .CLKS_PER_BIT(CLKS_PER_BIT)
    ) u_tx (
        .clk      (clk),
        .rst_n    (rst_n),
        .tx_start (tx_start),
        .tx_byte  (tx_byte),
        .tx_busy  (tx_busy),
        .tx_pin   (uart_tx)
    );

    reg               mask_wr_en;
    reg        [6:0]  mask_wr_addr;
    reg        [5:0]  mask_wr_data;
    reg               w_wr_en;
    reg        [7:0]  w_wr_addr;
    reg signed [7:0]  w_wr_data;
    reg               core_start;

    wire              core_busy;
    wire              core_done;
    wire       [7:0]  core_count0;
    wire       [7:0]  core_count1;
    wire       [7:0]  core_count2;
    wire       [7:0]  core_count3;
    wire       [7:0]  core_status;
    wire       [31:0] core_cycles;
    wire       [31:0] core_synapse_adds;

    snn_core #(
        .WEIGHT_INIT_FILE(WEIGHT_INIT_FILE)
    ) u_core (
        .clk          (clk),
        .rst_n        (rst_n),
        .mask_wr_en   (mask_wr_en),
        .mask_wr_addr (mask_wr_addr),
        .mask_wr_data (mask_wr_data),
        .w_wr_en      (w_wr_en),
        .w_wr_addr    (w_wr_addr),
        .w_wr_data    (w_wr_data),
        .start        (core_start),
        .busy         (core_busy),
        .done         (core_done),
        .count0       (core_count0),
        .count1       (core_count1),
        .count2       (core_count2),
        .count3       (core_count3),
        .status       (core_status),
        .cycle_count  (core_cycles),
        .synapse_adds (core_synapse_adds)
    );

    localparam [3:0] P_SYNC0      = 4'd0;
    localparam [3:0] P_SYNC1      = 4'd1;
    localparam [3:0] P_RX_MASKS   = 4'd2;
    localparam [3:0] P_RX_WEIGHTS = 4'd3;
    localparam [3:0] P_RX_CHK     = 4'd4;
    localparam [3:0] P_RUN_CORE   = 4'd5;
    localparam [3:0] P_PREP_TX    = 4'd6;
    localparam [3:0] P_TX_SEND    = 4'd7;
    localparam [3:0] P_TX_WAIT    = 4'd8;

    localparam [7:0] SYNC_BYTE0   = 8'hAA;
    localparam [7:0] CMD_INFER    = 8'h55;
    localparam [7:0] CMD_TELEM    = 8'h56;
    localparam [7:0] CMD_WEIGHTS  = 8'h57;

    reg [3:0]  p_state;
    reg [7:0]  active_cmd;
    reg [7:0]  rx_idx;
    reg [7:0]  rx_xor;
    reg        rx_err_seen;
    reg [23:0] rx_timeout_cnt;

    reg [7:0]  tx_buf [0:11];
    reg [3:0]  tx_idx;

    reg [31:0] last_cycles;
    reg [31:0] last_synapse_adds;
    reg [7:0]  last_status;
    reg        err_sticky;

    reg [24:0] hb_cnt;
    reg [20:0] act_stretch;

    wire [7:0] tx_xor_0_10 = tx_buf[0] ^ tx_buf[1] ^ tx_buf[2] ^ tx_buf[3] ^
                             tx_buf[4] ^ tx_buf[5] ^ tx_buf[6] ^ tx_buf[7] ^
                             tx_buf[8] ^ tx_buf[9] ^ tx_buf[10];

    integer m;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            hb_cnt      <= 25'd0;
            act_stretch <= 21'd0;
        end else begin
            hb_cnt <= hb_cnt + 25'd1;
            if (core_start) begin
                act_stretch <= 21'd1_080_000; // stretch led pulse to ~40 ms
            end else if (act_stretch != 21'd0) begin
                act_stretch <= act_stretch - 21'd1;
            end
        end
    end

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            p_state           <= P_SYNC0;
            active_cmd        <= CMD_INFER;
            rx_idx            <= 8'd0;
            rx_xor            <= 8'd0;
            rx_err_seen       <= 1'b0;
            rx_timeout_cnt    <= 24'd0;
            mask_wr_en        <= 1'b0;
            mask_wr_addr      <= 7'd0;
            mask_wr_data      <= 6'd0;
            w_wr_en           <= 1'b0;
            w_wr_addr         <= 8'd0;
            w_wr_data         <= 8'sd0;
            core_start        <= 1'b0;
            tx_start          <= 1'b0;
            tx_byte           <= 8'd0;
            tx_idx            <= 4'd0;
            last_cycles       <= 32'd0;
            last_synapse_adds <= 32'd0;
            last_status       <= 8'd0;
            err_sticky        <= 1'b0;
            for (m = 0; m < 12; m = m + 1) begin
                tx_buf[m] <= 8'd0;
            end
        end else begin
            mask_wr_en <= 1'b0;
            w_wr_en    <= 1'b0;
            core_start <= 1'b0;
            tx_start   <= 1'b0;

            // bail back to sync if a packet stops partway
            if ((p_state == P_SYNC1) || (p_state == P_RX_MASKS) ||
                (p_state == P_RX_WEIGHTS) || (p_state == P_RX_CHK)) begin
                if (rx_valid || rx_frame_err) begin
                    rx_timeout_cnt <= 24'd0;
                end else if (rx_timeout_cnt == RX_TIMEOUT_CLKS[23:0] - 24'd1) begin
                    rx_timeout_cnt <= 24'd0;
                    p_state        <= P_SYNC0;
                end else begin
                    rx_timeout_cnt <= rx_timeout_cnt + 24'd1;
                end
            end else begin
                rx_timeout_cnt <= 24'd0;
            end

            case (p_state)
                P_SYNC0: begin
                    rx_err_seen <= 1'b0;
                    if (rx_frame_err) begin
                        err_sticky <= 1'b1;
                    end else if (rx_valid && (rx_byte == SYNC_BYTE0)) begin
                        rx_xor  <= SYNC_BYTE0;
                        p_state <= P_SYNC1;
                    end
                end

                // stay in sync1 on back to back 0xaa bytes
                P_SYNC1: begin
                    if (rx_frame_err) begin
                        err_sticky <= 1'b1;
                        p_state    <= P_SYNC0;
                    end else if (rx_valid) begin
                        if (rx_byte == CMD_INFER) begin
                            active_cmd <= CMD_INFER;
                            rx_xor     <= rx_xor ^ CMD_INFER;
                            rx_idx     <= 8'd0;
                            p_state    <= P_RX_MASKS;
                        end else if (rx_byte == CMD_TELEM) begin
                            active_cmd <= CMD_TELEM;
                            rx_xor     <= rx_xor ^ CMD_TELEM;
                            p_state    <= P_RX_CHK;
                        end else if (rx_byte == CMD_WEIGHTS) begin
                            active_cmd <= CMD_WEIGHTS;
                            rx_xor     <= rx_xor ^ CMD_WEIGHTS;
                            rx_idx     <= 8'd0;
                            p_state    <= P_RX_WEIGHTS;
                        end else if (rx_byte == SYNC_BYTE0) begin
                            rx_xor  <= SYNC_BYTE0;
                            p_state <= P_SYNC1;
                        end else begin
                            p_state <= P_SYNC0;
                        end
                    end
                end

                P_RX_MASKS: begin
                    if (rx_frame_err) begin
                        rx_err_seen <= 1'b1;
                        err_sticky  <= 1'b1;
                        if (rx_idx == 8'd127) begin
                            p_state <= P_RX_CHK;
                        end else begin
                            rx_idx <= rx_idx + 8'd1;
                        end
                    end else if (rx_valid) begin
                        mask_wr_en   <= 1'b1;
                        mask_wr_addr <= rx_idx[6:0];
                        mask_wr_data <= rx_byte[5:0];
                        rx_xor       <= rx_xor ^ rx_byte;
                        if (rx_idx == 8'd127) begin
                            p_state <= P_RX_CHK;
                        end else begin
                            rx_idx <= rx_idx + 8'd1;
                        end
                    end
                end

                P_RX_WEIGHTS: begin
                    if (rx_frame_err) begin
                        rx_err_seen <= 1'b1;
                        err_sticky  <= 1'b1;
                        if (rx_idx == 8'd159) begin
                            p_state <= P_RX_CHK;
                        end else begin
                            rx_idx <= rx_idx + 8'd1;
                        end
                    end else if (rx_valid) begin
                        w_wr_en   <= 1'b1;
                        w_wr_addr <= rx_idx;
                        w_wr_data <= $signed(rx_byte);
                        rx_xor    <= rx_xor ^ rx_byte;
                        if (rx_idx == 8'd159) begin
                            p_state <= P_RX_CHK;
                        end else begin
                            rx_idx <= rx_idx + 8'd1;
                        end
                    end
                end

                P_RX_CHK: begin
                    if (rx_frame_err || (rx_valid && (rx_err_seen || ((rx_xor ^ rx_byte) != 8'h00)))) begin
                        // bad checksum or framing so reply with error bit instead of running
                        err_sticky  <= 1'b1;
                        last_status <= 8'h80;
                        tx_buf[0]   <= SYNC_BYTE0;
                        tx_buf[1]   <= active_cmd;
                        tx_buf[2]   <= 8'd0;
                        tx_buf[3]   <= 8'd0;
                        tx_buf[4]   <= 8'd0;
                        tx_buf[5]   <= 8'd0;
                        tx_buf[6]   <= 8'h80;
                        tx_buf[7]   <= 8'd0;
                        tx_buf[8]   <= 8'd0;
                        tx_buf[9]   <= 8'd0;
                        tx_buf[10]  <= 8'd0;
                        p_state     <= P_PREP_TX;
                    end else if (rx_valid) begin
                        err_sticky <= 1'b0;
                        if (active_cmd == CMD_INFER) begin
                            core_start <= 1'b1;
                            p_state    <= P_RUN_CORE;
                        end else if (active_cmd == CMD_TELEM) begin
                            tx_buf[0]  <= SYNC_BYTE0;
                            tx_buf[1]  <= CMD_TELEM;
                            tx_buf[2]  <= last_cycles[7:0];
                            tx_buf[3]  <= last_cycles[15:8];
                            tx_buf[4]  <= last_cycles[23:16];
                            tx_buf[5]  <= last_cycles[31:24];
                            tx_buf[6]  <= last_synapse_adds[7:0];
                            tx_buf[7]  <= last_synapse_adds[15:8];
                            tx_buf[8]  <= last_synapse_adds[23:16];
                            tx_buf[9]  <= last_synapse_adds[31:24];
                            tx_buf[10] <= last_status;
                            p_state    <= P_PREP_TX;
                        end else begin
                            tx_buf[0]  <= SYNC_BYTE0;
                            tx_buf[1]  <= CMD_WEIGHTS;
                            tx_buf[2]  <= 8'd160;
                            tx_buf[3]  <= 8'd0;
                            tx_buf[4]  <= 8'd0;
                            tx_buf[5]  <= 8'd0;
                            tx_buf[6]  <= 8'h40;
                            tx_buf[7]  <= 8'd0;
                            tx_buf[8]  <= 8'd0;
                            tx_buf[9]  <= 8'd0;
                            tx_buf[10] <= 8'd0;
                            p_state    <= P_PREP_TX;
                        end
                    end
                end

                P_RUN_CORE: begin
                    if (core_done) begin
                        last_cycles       <= core_cycles;
                        last_synapse_adds <= core_synapse_adds;
                        last_status       <= core_status;

                        tx_buf[0]  <= SYNC_BYTE0;
                        tx_buf[1]  <= CMD_INFER;
                        tx_buf[2]  <= core_count0;
                        tx_buf[3]  <= core_count1;
                        tx_buf[4]  <= core_count2;
                        tx_buf[5]  <= core_count3;
                        tx_buf[6]  <= core_status;
                        tx_buf[7]  <= core_cycles[7:0];
                        tx_buf[8]  <= core_cycles[15:8];
                        tx_buf[9]  <= core_cycles[23:16];
                        tx_buf[10] <= core_cycles[31:24];
                        p_state    <= P_PREP_TX;
                    end
                end

                P_PREP_TX: begin
                    tx_buf[11] <= tx_xor_0_10;
                    tx_idx     <= 4'd0;
                    p_state    <= P_TX_SEND;
                end

                P_TX_SEND: begin
                    if (!tx_busy) begin
                        tx_byte  <= tx_buf[tx_idx];
                        tx_start <= 1'b1;
                        p_state  <= P_TX_WAIT;
                    end
                end

                // wait for tx_busy to go up and come back down
                P_TX_WAIT: begin
                    if (!tx_start && !tx_busy) begin
                        if (tx_idx == 4'd11) begin
                            p_state <= P_SYNC0;
                        end else begin
                            tx_idx  <= tx_idx + 4'd1;
                            p_state <= P_TX_SEND;
                        end
                    end
                end

                default: p_state <= P_SYNC0;
            endcase
        end
    end

    // active low leds heartbeat busy tamper abstain valid rx err
    assign led_n[0] = ~hb_cnt[24];
    assign led_n[1] = ~(core_busy | (act_stretch != 21'd0));
    assign led_n[2] = ~last_status[5];
    assign led_n[3] = ~last_status[2];
    assign led_n[4] = ~last_status[6];
    assign led_n[5] = ~err_sticky;

endmodule

`default_nettype wire
