module uart_tx #(
    parameter integer CLK_FREQ = 50_000_000,
    parameter integer UART_BPS = 115_200
)(
    input               clk,
    input               rst_n,
    input               uart_tx_en,
    input       [7:0]   uart_tx_data,
    output reg          uart_txd,
    output reg          uart_tx_busy
);

// 四舍五入得到每个UART位所包含的系统时钟周期数 | Round to obtain the number of system clock cycles per UART bit.
localparam integer BAUD_CNT_MAX =
    (CLK_FREQ + UART_BPS / 2) / UART_BPS;

reg [7:0]  tx_data_r;
reg [3:0]  tx_bit_index;
reg [15:0] baud_cnt;

// 接收一个待发送字节，并在停止位结束时释放busy | Accept a transmit byte and release busy after its stop bit ends.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        tx_data_r    <= 8'd0;
        uart_tx_busy <= 1'b0;
    end
    else if (uart_tx_en && !uart_tx_busy) begin
        tx_data_r    <= uart_tx_data;
        uart_tx_busy <= 1'b1;
    end
    else if (
        uart_tx_busy &&
        tx_bit_index == 4'd9 &&
        baud_cnt == BAUD_CNT_MAX - 1
    ) begin
        tx_data_r    <= 8'd0;
        uart_tx_busy <= 1'b0;
    end
end

// 波特率计数 | Baud-rate counting.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        baud_cnt <= 16'd0;
    end
    else if (!uart_tx_busy) begin
        baud_cnt <= 16'd0;
    end
    else if (baud_cnt == BAUD_CNT_MAX - 1) begin
        baud_cnt <= 16'd0;
    end
    else begin
        baud_cnt <= baud_cnt + 16'd1;
    end
end

// 起始位、8个数据位和停止位计数 | Count the start bit, eight data bits, and stop bit.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        tx_bit_index <= 4'd0;
    end
    else if (!uart_tx_busy) begin
        tx_bit_index <= 4'd0;
    end
    else if (baud_cnt == BAUD_CNT_MAX - 1) begin
        if (tx_bit_index == 4'd9)
            tx_bit_index <= 4'd0;
        else
            tx_bit_index <= tx_bit_index + 4'd1;
    end
end

// UART采用8N1格式，数据低位先发 | UART uses 8N1 and sends the least significant bit first.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        uart_txd <= 1'b1;
    end
    else if (uart_tx_busy) begin
        case (tx_bit_index)
            4'd0: uart_txd <= 1'b0;
            4'd1: uart_txd <= tx_data_r[0];
            4'd2: uart_txd <= tx_data_r[1];
            4'd3: uart_txd <= tx_data_r[2];
            4'd4: uart_txd <= tx_data_r[3];
            4'd5: uart_txd <= tx_data_r[4];
            4'd6: uart_txd <= tx_data_r[5];
            4'd7: uart_txd <= tx_data_r[6];
            4'd8: uart_txd <= tx_data_r[7];
            4'd9: uart_txd <= 1'b1;
            default: uart_txd <= 1'b1;
        endcase
    end
    else begin
        uart_txd <= 1'b1;
    end
end

endmodule
