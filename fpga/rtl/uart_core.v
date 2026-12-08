// UART收发封装，统一时钟与波特率。 / UART TX/RX wrapper with shared clock and baud-rate parameters.
module uart_core #(
    parameter integer CLK_FREQ = 50_000_000,
    parameter integer UART_BPS = 115_200
)(
    input               clk,
    input               rst_n,

    input       [7:0]   uart_tx_data,
    input               uart_tx_en,
    output              uart_txd,
    output              uart_tx_busy,

    input               uart_rxd,
    output              uart_rx_done,
    output      [7:0]   uart_rx_data
);

uart_rx #(
    .CLK_FREQ (CLK_FREQ),
    .UART_BPS (UART_BPS)
) u_uart_rx (
    .clk          (clk),
    .rst_n        (rst_n),
    .uart_rxd     (uart_rxd),
    .uart_rx_done (uart_rx_done),
    .uart_rx_data (uart_rx_data)
);

uart_tx #(
    .CLK_FREQ (CLK_FREQ),
    .UART_BPS (UART_BPS)
) u_uart_tx (
    .clk          (clk),
    .rst_n        (rst_n),
    .uart_tx_en   (uart_tx_en),
    .uart_tx_data (uart_tx_data),
    .uart_txd     (uart_txd),
    .uart_tx_busy (uart_tx_busy)
);

endmodule
