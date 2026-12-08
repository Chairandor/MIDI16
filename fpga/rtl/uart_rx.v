module uart_rx #(
    parameter integer CLK_FREQ = 50_000_000,
    parameter integer UART_BPS = 115_200
)(
    input               clk,
    input               rst_n,
    input               uart_rxd,
    output reg          uart_rx_done,
    output reg  [7:0]   uart_rx_data
);

localparam integer BAUD_CNT_MAX =
    (CLK_FREQ + UART_BPS / 2) / UART_BPS;
localparam integer BAUD_HALF = BAUD_CNT_MAX / 2;

localparam [1:0] RX_IDLE  = 2'd0;
localparam [1:0] RX_START = 2'd1;
localparam [1:0] RX_DATA  = 2'd2;
localparam [1:0] RX_STOP  = 2'd3;

reg uart_rxd_meta;
reg uart_rxd_sync;
reg uart_rxd_sync_d;

reg [1:0]  rx_state;
reg [2:0]  rx_bit_index;
reg [15:0] baud_cnt;
reg [7:0]  rx_shift;

wire start_fall;

assign start_fall = uart_rxd_sync_d && !uart_rxd_sync;

// UART RX来自外部设备，先进行两级同步 | UART RX comes from an external device and first passes through two synchronization stages.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        uart_rxd_meta   <= 1'b1;
        uart_rxd_sync   <= 1'b1;
        uart_rxd_sync_d <= 1'b1;
    end
    else begin
        uart_rxd_meta   <= uart_rxd;
        uart_rxd_sync   <= uart_rxd_meta;
        uart_rxd_sync_d <= uart_rxd_sync;
    end
end

// 在每一位的中心附近采样，接收格式为8N1 | Sample near each bit center using the 8N1 receive format.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        rx_state      <= RX_IDLE;
        rx_bit_index  <= 3'd0;
        baud_cnt      <= 16'd0;
        rx_shift      <= 8'd0;
        uart_rx_done  <= 1'b0;
        uart_rx_data  <= 8'd0;
    end
    else begin
        uart_rx_done <= 1'b0;

        case (rx_state)
            RX_IDLE: begin
                baud_cnt     <= 16'd0;
                rx_bit_index <= 3'd0;

                if (start_fall)
                    rx_state <= RX_START;
            end

            RX_START: begin
                if (baud_cnt == BAUD_HALF - 1) begin
                    baud_cnt <= 16'd0;

                    // 起始位中点仍为低电平才认为起始位有效 | Accept the start bit only if it is still low at its center.
                    if (!uart_rxd_sync)
                        rx_state <= RX_DATA;
                    else
                        rx_state <= RX_IDLE;
                end
                else begin
                    baud_cnt <= baud_cnt + 16'd1;
                end
            end

            RX_DATA: begin
                if (baud_cnt == BAUD_CNT_MAX - 1) begin
                    baud_cnt <= 16'd0;
                    rx_shift[rx_bit_index] <= uart_rxd_sync;

                    if (rx_bit_index == 3'd7)
                        rx_state <= RX_STOP;
                    else
                        rx_bit_index <= rx_bit_index + 3'd1;
                end
                else begin
                    baud_cnt <= baud_cnt + 16'd1;
                end
            end

            RX_STOP: begin
                if (baud_cnt == BAUD_CNT_MAX - 1) begin
                    baud_cnt <= 16'd0;
                    rx_state <= RX_IDLE;

                    // 只有停止位为高时才提交本字节 | Commit the byte only if the stop bit is high.
                    if (uart_rxd_sync) begin
                        uart_rx_data <= rx_shift;
                        uart_rx_done <= 1'b1;
                    end
                end
                else begin
                    baud_cnt <= baud_cnt + 16'd1;
                end
            end

            default: begin
                rx_state <= RX_IDLE;
                baud_cnt <= 16'd0;
            end
        endcase
    end
end

endmodule
