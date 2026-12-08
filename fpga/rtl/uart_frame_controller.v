module uart_frame_controller(
    //系统 | System signals.
    input               clk,
    input               rst_n,

    //UART接收模块 | UART receive interface.
    input               uart_rx_done,
    input       [7:0]   uart_rx_data,

    //UART发送模块 | UART transmit interface.
    input               uart_tx_busy,
    output reg          uart_tx_en,
    output reg  [7:0]   uart_tx_data,

    //采集模块 | Acquisition interface.
    //约定：data[7:0]为CH0，data[15:8]为CH1，依次类推 | Data layout: data[7:0] is CH0, data[15:8] is CH1, and so on.
    input       [127:0] frame_data,
    input               frame_valid
);

//============================================================
// 命令定义：电脑以单字节形式发送 | Command definitions: the PC sends one byte per command.
//============================================================
localparam [7:0] CMD_READ_ONCE    = 8'h01;  //读取一次 | Read once.
localparam [7:0] CMD_STREAM_START = 8'h02;  //开始连续读取 | Start continuous reading.
localparam [7:0] CMD_STREAM_STOP  = 8'h03;  //停止连续读取 | Stop continuous reading.

//============================================================
// FPGA发送给电脑的数据帧 | Data frame sent from the FPGA to the PC.
//
// AA 55 | TYPE | LEN | SEQ | CH0...CH15 | CHECKSUM | 帧格式：帧头、类型、长度、序号、16路数据、校验和。
//
// CHECKSUM = TYPE ^ LEN ^ SEQ ^ CH0 ^ ... ^ CH15 | 校验和为 TYPE 至 CH15 的逐字节异或。
//============================================================
localparam [7:0] FRAME_HEAD1      = 8'hAA;
localparam [7:0] FRAME_HEAD2      = 8'h55;
localparam [7:0] FRAME_TYPE_DATA  = 8'h80;
localparam [7:0] FRAME_DATA_LEN   = 8'h10;
localparam [4:0] FRAME_LAST_INDEX = 5'd21;

//============================================================
// 发送状态机 | Transmit state machine.
//============================================================
localparam [1:0] TX_IDLE      = 2'd0;
localparam [1:0] TX_EN_PULSE  = 2'd1;
localparam [1:0] TX_WAIT_BUSY = 2'd2;
localparam [1:0] TX_WAIT_DONE = 2'd3;

//工作模式 | Operating mode.
reg         stream_enable;
reg         once_pending;

//完整帧缓存 | Complete-frame buffer.
reg [127:0] data_r;
reg         frame_pending;
reg [7:0]   frame_seq_r;
reg [7:0]   seq_counter;
reg [7:0]   checksum_r;

//发送状态 | Transmit state.
reg [1:0]   tx_state;
reg [4:0]   tx_index;

//组合信号 | Combinational signals.
wire cmd_read_once;
wire cmd_stream_start;
wire cmd_stream_stop;
wire valid_command;
wire frame_capture;
wire tx_frame_complete;

//============================================================
// 命令译码 | Command decoding.
//============================================================
assign cmd_read_once =
    uart_rx_done &&
    (uart_rx_data == CMD_READ_ONCE);

assign cmd_stream_start =
    uart_rx_done &&
    (uart_rx_data == CMD_STREAM_START);

assign cmd_stream_stop =
    uart_rx_done &&
    (uart_rx_data == CMD_STREAM_STOP);

assign valid_command =
    cmd_read_once ||
    cmd_stream_start ||
    cmd_stream_stop;

//收到命令的同一时钟不抓取采集数据 | Do not capture acquisition data in the same clock cycle that receives a command.
//使新命令从下一完整采集帧开始生效 | Apply a new command starting from the next complete acquisition frame.
assign frame_capture =
    frame_valid &&
    !frame_pending &&
    (stream_enable || once_pending) &&
    !valid_command;

//最后一个UART字节发送完成 | The final UART byte has finished transmitting.
assign tx_frame_complete =
    (tx_state == TX_WAIT_DONE) &&
    (tx_index == FRAME_LAST_INDEX) &&
    !uart_tx_busy;

//============================================================
// 计算一帧数据的异或校验值 | Calculate the XOR checksum of one frame.
//============================================================
function [7:0] calc_checksum;

    input [127:0] frame_data;
    input [7:0]   frame_seq;

    begin
        calc_checksum =
            FRAME_TYPE_DATA ^
            FRAME_DATA_LEN  ^
            frame_seq       ^
            frame_data[7:0]     ^
            frame_data[15:8]    ^
            frame_data[23:16]   ^
            frame_data[31:24]   ^
            frame_data[39:32]   ^
            frame_data[47:40]   ^
            frame_data[55:48]   ^
            frame_data[63:56]   ^
            frame_data[71:64]   ^
            frame_data[79:72]   ^
            frame_data[87:80]   ^
            frame_data[95:88]   ^
            frame_data[103:96]  ^
            frame_data[111:104] ^
            frame_data[119:112] ^
            frame_data[127:120];
    end

endfunction

//============================================================
// 根据字节索引选择当前要发送的数据 | Select the current transmit byte using its byte index.
//============================================================
function [7:0] select_tx_byte;

    input [4:0]   index;
    input [127:0] frame_data;
    input [7:0]   frame_seq;
    input [7:0]   frame_checksum;

    begin
        case (index)

            //帧头 | Frame header.
            5'd0:  select_tx_byte = FRAME_HEAD1;
            5'd1:  select_tx_byte = FRAME_HEAD2;

            //帧信息 | Frame metadata.
            5'd2:  select_tx_byte = FRAME_TYPE_DATA;
            5'd3:  select_tx_byte = FRAME_DATA_LEN;
            5'd4:  select_tx_byte = frame_seq;

            //16路传感器数据 | Sixteen sensor channel readings.
            5'd5:  select_tx_byte = frame_data[7:0];
            5'd6:  select_tx_byte = frame_data[15:8];
            5'd7:  select_tx_byte = frame_data[23:16];
            5'd8:  select_tx_byte = frame_data[31:24];
            5'd9:  select_tx_byte = frame_data[39:32];
            5'd10: select_tx_byte = frame_data[47:40];
            5'd11: select_tx_byte = frame_data[55:48];
            5'd12: select_tx_byte = frame_data[63:56];
            5'd13: select_tx_byte = frame_data[71:64];
            5'd14: select_tx_byte = frame_data[79:72];
            5'd15: select_tx_byte = frame_data[87:80];
            5'd16: select_tx_byte = frame_data[95:88];
            5'd17: select_tx_byte = frame_data[103:96];
            5'd18: select_tx_byte = frame_data[111:104];
            5'd19: select_tx_byte = frame_data[119:112];
            5'd20: select_tx_byte = frame_data[127:120];

            //异或校验 | XOR checksum.
            5'd21: select_tx_byte = frame_checksum;

            default:
                select_tx_byte = 8'h00;

        endcase
    end

endfunction

//============================================================
// 命令处理 | Command handling.
//============================================================
always @(posedge clk or negedge rst_n) begin

    if (!rst_n) begin
        stream_enable <= 1'b0;
        once_pending  <= 1'b0;
    end

    else if (cmd_stream_stop) begin
        //停止命令不截断当前正在发送的数据帧 | The stop command does not truncate a frame already being transmitted.
        //只取消后续帧 | Cancel subsequent frames only.
        stream_enable <= 1'b0;
        once_pending  <= 1'b0;
    end

    else if (cmd_stream_start) begin
        stream_enable <= 1'b1;
        once_pending  <= 1'b0;
    end

    else if (cmd_read_once) begin
        //单次读取命令退出连续模式 | A single-read command exits continuous mode
        //并等待下一完整采集帧 | and waits for the next complete acquisition frame.
        stream_enable <= 1'b0;
        once_pending  <= 1'b1;
    end

    else if (frame_capture && once_pending) begin
        //单次请求在成功缓存一帧后清除 | Clear the single-frame request after one frame is buffered successfully.
        once_pending <= 1'b0;
    end

end

//============================================================
// 完整采集帧缓存 | Complete acquisition-frame buffer.
//============================================================
always @(posedge clk or negedge rst_n) begin

    if (!rst_n) begin
        data_r        <= 128'd0;
        frame_pending <= 1'b0;
        frame_seq_r   <= 8'd0;
        seq_counter   <= 8'd0;
        checksum_r    <= 8'd0;
    end

    //整帧已经发送完成 | The entire frame has finished transmitting.
    else if (tx_frame_complete) begin
        frame_pending <= 1'b0;
    end

    //缓存一帧新的采集数据 | Buffer a newly acquired frame.
    else if (frame_capture) begin
        data_r        <= frame_data;
        frame_pending <= 1'b1;

        frame_seq_r   <= seq_counter;
        checksum_r    <= calc_checksum(
            frame_data,
            seq_counter
        );

        seq_counter <= seq_counter + 1'b1;
    end

end

//============================================================
// 数据帧逐字节发送 | Transmit the data frame one byte at a time.
//============================================================
always @(posedge clk or negedge rst_n) begin

    if (!rst_n) begin
        uart_tx_en   <= 1'b0;
        uart_tx_data <= 8'd0;
        tx_state     <= TX_IDLE;
        tx_index     <= 5'd0;
    end

    else begin
        //默认拉低，只在提交新字节时产生单周期脉冲 | Default low; issue a one-cycle pulse only when submitting a new byte.
        uart_tx_en <= 1'b0;

        case (tx_state)

            //================================================
            // 等待完整数据帧 | Wait for a complete data frame.
            //================================================
            TX_IDLE: begin
                tx_index <= 5'd0;

                if (frame_pending && !uart_tx_busy) begin
                    uart_tx_data <= select_tx_byte(
                        5'd0,
                        data_r,
                        frame_seq_r,
                        checksum_r
                    );

                    uart_tx_en <= 1'b1;
                    tx_state   <= TX_EN_PULSE;
                end
            end

            //================================================
            // uart_tx_en已经保持一个时钟周期 | uart_tx_en has remained high for one clock cycle.
            //================================================
            TX_EN_PULSE: begin
                tx_state <= TX_WAIT_BUSY;
            end

            //================================================
            // 确认uart_tx已经接收当前字节 | Confirm that uart_tx has accepted the current byte.
            //================================================
            TX_WAIT_BUSY: begin
                if (uart_tx_busy)
                    tx_state <= TX_WAIT_DONE;
            end

            //================================================
            // 等待当前字节发送完成 | Wait for the current byte to finish transmitting.
            //================================================
            TX_WAIT_DONE: begin

                if (!uart_tx_busy) begin

                    //最后一个字节已经发送完成 | The final byte has finished transmitting.
                    if (tx_index == FRAME_LAST_INDEX) begin
                        tx_state <= TX_IDLE;
                    end

                    //准备发送下一个字节 | Prepare the next byte for transmission.
                    else begin
                        tx_index <= tx_index + 1'b1;

                        uart_tx_data <= select_tx_byte(
                            tx_index + 1'b1,
                            data_r,
                            frame_seq_r,
                            checksum_r
                        );

                        uart_tx_en <= 1'b1;
                        tx_state   <= TX_EN_PULSE;
                    end

                end
            end

            default: begin
                tx_state <= TX_IDLE;
                tx_index <= 5'd0;
            end

        endcase
    end

end

endmodule
