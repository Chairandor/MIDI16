module at8591_acq #(
    // AT8591控制字0x02：关闭DAC、四路单端输入、 | AT8591 control byte 0x02: DAC disabled, four single-ended inputs,
    // 关闭自动递增并选择AIN2。 | auto-increment disabled, and AIN2 selected.
    parameter [7:0] CONTROL_BYTE = 8'h02
)(
    input               clk,
    input               rst_n,

    // 与i2c_dri相连的事务接口。 | Transaction interface connected to i2c_dri.
    output reg          i2c_read,
    output reg          i2c_exec,
    output reg  [15:0]  i2c_addr,
    output reg  [7:0]   i2c_data_w,
    input       [7:0]   i2c_data_r,
    input               i2c_done,

    // 传感器采样接口。 | Sensor sampling interface.
    output reg  [7:0]   sample_data,
    output reg  [3:0]   mux_channel,
    output reg          sample_valid
);

localparam [2:0] ACQ_FRAME_WAIT    = 3'd0;
localparam [2:0] ACQ_NEXT_CHANNEL  = 3'd1;
localparam [2:0] ACQ_MUX_SETTLE    = 3'd2;
localparam [2:0] ACQ_FIRST_START   = 3'd3;
localparam [2:0] ACQ_FIRST_WAIT    = 3'd4;
localparam [2:0] ACQ_SECOND_START  = 3'd5;
localparam [2:0] ACQ_SECOND_WAIT   = 3'd6;

reg [2:0]  acq_state;
reg [18:0] wait_count;

always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
        i2c_read    <= 1'b0;
        i2c_exec    <= 1'b0;
        i2c_addr    <= 16'd0;
        i2c_data_w  <= 8'd0;
        sample_data <= 8'd0;
        mux_channel <= 4'd0;
        sample_valid <= 1'b0;

        acq_state   <= ACQ_FRAME_WAIT;
        wait_count  <= 19'd0;
    end
    else begin
        // 脉冲类输出默认拉低，只在相应状态中保持一个clk周期。 | Pulse outputs default low and remain high for one clk cycle only in the corresponding state.
        i2c_exec     <= 1'b0;
        i2c_data_w   <= 8'd0;
        sample_valid <= 1'b0;

        case (acq_state)
            ACQ_FRAME_WAIT: begin
                if (wait_count == 19'd39) begin
                    mux_channel <= 4'd0;
                    acq_state   <= ACQ_MUX_SETTLE;
                    wait_count  <= 19'd0;
                end
                else begin
                    wait_count <= wait_count + 19'd1;
                end
            end

            ACQ_NEXT_CHANNEL: begin
                mux_channel <= mux_channel + 4'd1;
                acq_state   <= ACQ_MUX_SETTLE;
            end

            ACQ_MUX_SETTLE: begin
                if (wait_count == 19'd396) begin
                    acq_state  <= ACQ_FIRST_START;
                    wait_count <= 19'd0;
                end
                else begin
                    wait_count <= wait_count + 19'd1;
                end
            end

            ACQ_FIRST_START: begin
                i2c_exec  <= 1'b1;
                i2c_addr  <= {8'h00, CONTROL_BYTE};
                i2c_read  <= 1'b1;
                acq_state <= ACQ_FIRST_WAIT;
            end

            ACQ_FIRST_WAIT: begin
                if (i2c_done)
                    acq_state <= ACQ_SECOND_START;
            end

            ACQ_SECOND_START: begin
                i2c_exec  <= 1'b1;
                i2c_addr  <= {8'h00, CONTROL_BYTE};
                i2c_read  <= 1'b1;
                acq_state <= ACQ_SECOND_WAIT;
            end

            ACQ_SECOND_WAIT: begin
                if (i2c_done) begin
                    sample_data  <= i2c_data_r;
                    sample_valid <= 1'b1;

                    if (mux_channel == 4'd15)
                        acq_state <= ACQ_FRAME_WAIT;
                    else
                        acq_state <= ACQ_NEXT_CHANNEL;
                end
            end

            default: begin
                mux_channel <= 4'd0;
                acq_state   <= ACQ_FRAME_WAIT;
                wait_count  <= 19'd0;
            end
        endcase
    end
end

endmodule

