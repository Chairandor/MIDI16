module sensor_frame_buffer(
    input               clk,
    input               rst_n,

    // 来自at8591_acq低速时钟域的采样结果。 | Samples from the slow at8591_acq clock domain.
    input       [3:0]   mux_channel,
    input       [7:0]   sample_data,
    input               sample_valid,

    // 已在50 MHz系统时钟域完成消抖的按键。 | Buttons already debounced in the 50 MHz system clock domain.
    input               key0_filter,
    input               key1_filter,

    // 数码管当前显示的通道及数据。 | Channel and data currently shown on the seven-segment display.
    output reg  [3:0]   display_channel,
    output reg  [7:0]   display_data,

    // CH0位于frame_data[7:0]，CH15位于[127:120]。 | CH0 occupies frame_data[7:0], and CH15 occupies [127:120].
    output reg  [127:0] frame_data,
    output reg          frame_valid,

    // 同步后的单通道数据供打击检测使用。 | Synchronized channel sample for strike detection.
    output wire         channel_valid,
    output reg  [3:0]   channel_index,
    output reg  [7:0]   channel_value
);

reg sample_valid_meta;
reg sample_valid_sync;
reg sample_valid_sync_d;

reg [3:0] mux_channel_meta;
reg [7:0] sample_data_meta;

reg key0_filter_d;
reg key1_filter_d;

wire display_next;
wire display_previous;

assign channel_valid = sample_valid_sync && !sample_valid_sync_d;
assign display_next = key0_filter_d && !key0_filter;
assign display_previous = key1_filter_d && !key1_filter;

// 将采样完成脉冲及其配套地址、数据带入50 MHz系统时钟域。 | Transfer the completion pulse and its matching address and data into the 50 MHz system clock domain.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        sample_valid_meta   <= 1'b0;
        sample_valid_sync   <= 1'b0;
        sample_valid_sync_d <= 1'b0;
        mux_channel_meta    <= 4'd0;
        channel_index       <= 4'd0;
        sample_data_meta    <= 8'd0;
        channel_value       <= 8'd0;
    end
    else begin
        sample_valid_meta   <= sample_valid;
        sample_valid_sync   <= sample_valid_meta;
        sample_valid_sync_d <= sample_valid_sync;

        mux_channel_meta <= mux_channel;
        channel_index    <= mux_channel_meta;
        sample_data_meta <= sample_data;
        channel_value    <= sample_data_meta;
    end
end

// 缓存单通道数据，并在CH15写入后产生整帧有效脉冲。 | Buffer one channel sample and issue a full-frame valid pulse after writing CH15.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        frame_data  <= 128'd0;
        frame_valid <= 1'b0;
    end
    else begin
        frame_valid <= 1'b0;

        if (channel_valid) begin
            frame_data[channel_index * 8 +: 8] <= channel_value;

            if (channel_index == 4'd15)
                frame_valid <= 1'b1;
        end
    end
end

// 保存按键的上一周期电平，用于检测低有效按键的下降沿。 | Save the previous button levels to detect falling edges of the active-low buttons.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        key0_filter_d <= 1'b1;
        key1_filter_d <= 1'b1;
    end
    else begin
        key0_filter_d <= key0_filter;
        key1_filter_d <= key1_filter;
    end
end

// 4位通道号在0和15之间自然循环。 | The 4-bit channel number naturally wraps between 0 and 15.
always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        display_channel <= 4'd0;
    end
    else begin
        case ({display_next, display_previous})
            2'b10: display_channel <= display_channel + 4'd1;
            2'b01: display_channel <= display_channel - 4'd1;
            default: display_channel <= display_channel;
        endcase
    end
end

always @(*) begin
    display_data = frame_data[display_channel * 8 +: 8];
end

endmodule

