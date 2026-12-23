`timescale 1ns / 1ps
`default_nettype none

// bit bangs 115200 uart into tang_top to test sync bad checksum telemetry and weight load

module tb_tang_top;

    localparam real HOST_BIT_NS = 8680.556; // 115200 baud bit time in ns

    reg        clk;
    reg        btn_rst_n;
    reg        uart_rx;
    wire       uart_tx;
    wire [5:0] led_n;

    tang_top #(
        .CLK_HZ           (27_000_000),
        .BAUD             (115_200),
        .WEIGHT_INIT_FILE ("fpga/tb/vectors/weights.mem")
    ) dut (
        .clk       (clk),
        .btn_rst_n (btn_rst_n),
        .uart_rx   (uart_rx),
        .uart_tx   (uart_tx),
        .led_n     (led_n)
    );

    initial begin
        clk = 1'b0;
        forever #18.5185 clk = ~clk;
    end

    reg [7:0]  weight_banks[0:(5*160)-1];
    reg [7:0]  win_masks   [0:(24*128)-1];
    reg [47:0] win_exp     [0:23];

    reg [7:0]  rx_reply    [0:11];
    integer    total_errors;

    task uart_send;
        input [7:0] b;
        integer bit_i;
        begin
            uart_rx = 1'b0;
            #(HOST_BIT_NS);
            for (bit_i = 0; bit_i < 8; bit_i = bit_i + 1) begin
                uart_rx = b[bit_i];
                #(HOST_BIT_NS);
            end
            uart_rx = 1'b1;
            #(HOST_BIT_NS);
        end
    endtask

    task uart_recv;
        integer byte_i;
        integer bit_i;
        integer guard;
        reg [7:0] b;
        begin
            for (byte_i = 0; byte_i < 12; byte_i = byte_i + 1) begin
                guard = 0;
                while ((uart_tx !== 1'b0) && (guard < 500000)) begin
                    @(posedge clk);
                    guard = guard + 1;
                end
                if (uart_tx !== 1'b0) begin
                    $display("[FAIL] Timeout waiting for UART TX byte %0d!", byte_i);
                    $display("[FAILURE] UART simulation timed out.");
                    $finish;
                end

                // jump to middle of first data bit
                #(HOST_BIT_NS * 1.5);
                for (bit_i = 0; bit_i < 8; bit_i = bit_i + 1) begin
                    b[bit_i] = uart_tx;
                    if (bit_i < 7) #(HOST_BIT_NS);
                end

                #(HOST_BIT_NS);
                if (uart_tx !== 1'b1) begin
                    $display("[FAIL] Stop-bit framing error on TX byte %0d!", byte_i);
                    total_errors = total_errors + 1;
                end
                rx_reply[byte_i] = b;
            end
        end
    endtask

    task send_infer;
        input integer win_i;
        input         bad_chk;
        input         double_aa;
        reg [7:0] chk;
        reg [7:0] m_byte;
        integer t;
        begin
            fork
                begin : tx_proc
                    if (double_aa) begin
                        uart_send(8'hFF); // stray byte before frame
                        uart_send(8'hAA); // extra 0xaa sync byte
                    end
                    chk = 8'hAA ^ 8'h55;
                    uart_send(8'hAA);
                    uart_send(8'h55);
                    for (t = 0; t < 128; t = t + 1) begin
                        m_byte = win_masks[win_i * 128 + t] & 8'h3F;
                        chk    = chk ^ m_byte;
                        uart_send(m_byte);
                    end
                    if (bad_chk)
                        uart_send(chk ^ 8'hFF);
                    else
                        uart_send(chk);
                end
                begin : rx_proc
                    uart_recv();
                end
            join
        end
    endtask

    task send_telem;
        begin
            fork
                begin
                    uart_send(8'hAA);
                    uart_send(8'h56);
                    uart_send(8'hAA ^ 8'h56);
                end
                begin
                    uart_recv();
                end
            join
        end
    endtask

    task send_weights;
        input integer bank_i;
        reg [7:0] chk;
        reg [7:0] wb;
        integer k;
        begin
            fork
                begin
                    chk = 8'hAA ^ 8'h57;
                    uart_send(8'hAA);
                    uart_send(8'h57);
                    for (k = 0; k < 160; k = k + 1) begin
                        wb  = weight_banks[bank_i * 160 + k];
                        chk = chk ^ wb;
                        uart_send(wb);
                    end
                    uart_send(chk);
                end
                begin
                    uart_recv();
                end
            join
        end
    endtask

    function [7:0] calc_reply_xor;
        input integer dummy;
        integer i;
        reg [7:0] x;
        begin
            x = 8'd0;
            for (i = 0; i < 11; i = i + 1) x = x ^ rx_reply[i];
            calc_reply_xor = x;
        end
    endfunction

    reg [31:0] got_cycles;
    reg [31:0] telem_cyc;
    reg [31:0] got_syn_adds;
    reg [7:0]  exp_c0, exp_c1, exp_c2, exp_c3, exp_st;

    initial begin
        $readmemh("fpga/tb/vectors/banks.mem",    weight_banks);
        $readmemh("fpga/tb/vectors/masks.mem",    win_masks);
        $readmemh("fpga/tb/vectors/expected.mem", win_exp);

        total_errors = 0;
        uart_rx      = 1'b1;
        btn_rst_n    = 1'b0;

        // let power on reset counter finish
        repeat (8)   @(posedge clk);
        btn_rst_n = 1'b1;
        repeat (300) @(posedge clk);

        $display("========================================================================");
        $display("[UART-TB] Testing tang_top @ 27.000 MHz / 115200 8N1 over serial wires...");

        send_infer(0, 1'b0, 1'b1);
        got_cycles = {rx_reply[10], rx_reply[9], rx_reply[8], rx_reply[7]};
        exp_c0 = win_exp[0][39:32]; exp_c1 = win_exp[0][31:24];
        exp_c2 = win_exp[0][23:16]; exp_c3 = win_exp[0][15:8];
        exp_st = win_exp[0][7:0];

        if ((rx_reply[0] !== 8'hAA) || (rx_reply[1] !== 8'h55) ||
            (rx_reply[2] !== exp_c0) || (rx_reply[3] !== exp_c1) ||
            (rx_reply[4] !== exp_c2) || (rx_reply[5] !== exp_c3) ||
            (rx_reply[6] !== exp_st) || (got_cycles !== 32'd2945) ||
            (rx_reply[11] !== calc_reply_xor(0))) begin
            $display("[FAIL] Test 1 (Win 00 + double-0xAA sync): bad reply! st=0x%02x cyc=%0d", rx_reply[6], got_cycles);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 1: Win 00 (0xAA 0xAA 0x55 sync) -> counts=[%0d,%0d,%0d,%0d] st=0x%02x cycles=%0d chk=0x%02x",
                     rx_reply[2], rx_reply[3], rx_reply[4], rx_reply[5], rx_reply[6], got_cycles, rx_reply[11]);
        end

        send_telem();
        telem_cyc = {rx_reply[5], rx_reply[4], rx_reply[3], rx_reply[2]};
        got_syn_adds     = {rx_reply[9], rx_reply[8], rx_reply[7], rx_reply[6]};
        if ((rx_reply[0] !== 8'hAA) || (rx_reply[1] !== 8'h56) ||
            (telem_cyc !== 32'd2945) || (got_syn_adds !== 32'd0) ||
            (rx_reply[11] !== calc_reply_xor(0))) begin
            $display("[FAIL] Test 1b (0xAA 0x56 telemetry): cyc=%0d adds=%0d", telem_cyc, got_syn_adds);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 1b: Telemetry 0xAA 0x56 -> cycles=%0d, synapse_adds=%0d", telem_cyc, got_syn_adds);
        end

        send_infer(4, 1'b0, 1'b0);
        got_cycles = {rx_reply[10], rx_reply[9], rx_reply[8], rx_reply[7]};
        exp_c0 = win_exp[4][39:32]; exp_c1 = win_exp[4][31:24];
        exp_c2 = win_exp[4][23:16]; exp_c3 = win_exp[4][15:8];
        exp_st = win_exp[4][7:0];

        if ((rx_reply[0] !== 8'hAA) || (rx_reply[1] !== 8'h55) ||
            (rx_reply[2] !== exp_c0) || (rx_reply[3] !== exp_c1) ||
            (rx_reply[4] !== exp_c2) || (rx_reply[5] !== exp_c3) ||
            (rx_reply[6] !== exp_st) || (got_cycles !== 32'd11127) ||
            (rx_reply[11] !== calc_reply_xor(0)) ||
            (led_n[2] !== 1'b0)) begin
            $display("[FAIL] Test 2 (Win 04 Tamper Saw): st=0x%02x cyc=%0d led_n=%b", rx_reply[6], got_cycles, led_n);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 2: Win 04 (Tamper Saw) -> counts=[%0d,%0d,%0d,%0d] st=0x%02x cycles=%0d led_n[2]=0 (ON)",
                     rx_reply[2], rx_reply[3], rx_reply[4], rx_reply[5], rx_reply[6], got_cycles);
        end

        send_infer(1, 1'b1, 1'b0);
        if ((rx_reply[0] !== 8'hAA) || (rx_reply[1] !== 8'h55) ||
            (rx_reply[6] !== 8'h80) || (rx_reply[11] !== calc_reply_xor(0)) ||
            (led_n[5] !== 1'b0)) begin
            $display("[FAIL] Test 3 (Bad Checksum): st=0x%02x led_n=%b", rx_reply[6], led_n);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 3: Bad XOR checksum rejected -> status=0x%02x (rx_err_flag=1), led_n[5]=0 (ON)", rx_reply[6]);
        end

        send_weights(4);
        if ((rx_reply[0] !== 8'hAA) || (rx_reply[1] !== 8'h57) ||
            (rx_reply[6] !== 8'h40) || (rx_reply[11] !== calc_reply_xor(0)) ||
            (led_n[5] !== 1'b1)) begin // valid frame clears err led
            $display("[FAIL] Test 4a (Weight Load 0xAA 0x57): st=0x%02x", rx_reply[6]);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 4a: Loaded 160 int8 Bank 4 weights over UART (0xAA 0x57 ACK, err_sticky cleared)");
        end

        send_infer(23, 1'b0, 1'b0);
        got_cycles = {rx_reply[10], rx_reply[9], rx_reply[8], rx_reply[7]};
        exp_c0 = win_exp[23][39:32]; exp_c1 = win_exp[23][31:24];
        exp_c2 = win_exp[23][23:16]; exp_c3 = win_exp[23][15:8];
        exp_st = win_exp[23][7:0];

        if ((rx_reply[2] !== exp_c0) || (rx_reply[3] !== exp_c1) ||
            (rx_reply[4] !== exp_c2) || (rx_reply[5] !== exp_c3) ||
            (rx_reply[6] !== exp_st) || (got_cycles !== 32'd14987) ||
            (rx_reply[11] !== calc_reply_xor(0))) begin
            $display("[FAIL] Test 4b (Win 23 Dense E2E): counts=[%0d,%0d,%0d,%0d] st=0x%02x cyc=%0d",
                     rx_reply[2], rx_reply[3], rx_reply[4], rx_reply[5], rx_reply[6], got_cycles);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 4b: Win 23 (Dense E2E) -> counts=[%0d,%0d,%0d,%0d] st=0x%02x cycles=%0d",
                     rx_reply[2], rx_reply[3], rx_reply[4], rx_reply[5], rx_reply[6], got_cycles);
        end

        send_telem();
        telem_cyc = {rx_reply[5], rx_reply[4], rx_reply[3], rx_reply[2]};
        got_syn_adds     = {rx_reply[9], rx_reply[8], rx_reply[7], rx_reply[6]};
        if ((telem_cyc !== 32'd14987) || (got_syn_adds !== 32'd8688) ||
            (rx_reply[11] !== calc_reply_xor(0))) begin
            $display("[FAIL] Test 4c (Win 23 Telemetry): cyc=%0d adds=%0d", telem_cyc, got_syn_adds);
            total_errors = total_errors + 1;
        end else begin
            $display("[PASS] Test 4c: Win 23 Telemetry -> cycles=%0d, synapse_adds=%0d", telem_cyc, got_syn_adds);
        end

        $display("========================================================================");
        if (total_errors == 0) begin
            $display("[SUCCESS] UART FRAMING & TANG_TOP VERIFIED BIT-EXACT @ 27 MHz / 115200 8N1.");
        end else begin
            $display("[FAILURE] Total UART testbench errors: %0d", total_errors);
        end
        $finish;
    end

endmodule

`default_nettype wire
