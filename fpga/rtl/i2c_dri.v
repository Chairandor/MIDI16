//****************************************Copyright (c)***********************************// | 版权声明 / Copyright notice
//原子哥在线教学平台：www.yuanzige.com | ALIENTEK online learning platform: www.yuanzige.com
//技术支持：http://www.openedv.com/forum.php | Technical support: http://www.openedv.com/forum.php
//淘宝店铺：https://zhengdianyuanzi.tmall.com | Taobao store: https://zhengdianyuanzi.tmall.com
//关注微信公众平台微信号："正点原子"，免费获取ZYNQ & FPGA & STM32 & LINUX资料。 | Follow the ALIENTEK WeChat account for free ZYNQ, FPGA, STM32, and LINUX materials.
//版权所有，盗版必究。 | All rights reserved; unauthorized copying is prohibited.
//Copyright(C) 正点原子 2023-2033 | 版权所有：正点原子 / Copyright (C) ALIENTEK 2023-2033
//All rights reserved | 保留所有权利。
//----------------------------------------------------------------------------------------
// File name:           i2c_dri | 文件名：i2c_dri
// Created by:          正点原子 | 作者 / Created by: ALIENTEK
// Created date:        2018/3/12 11:17:33 | 创建日期：2018-03-12 11:17:33
// Version:             V1.0 | 版本：V1.0
// Descriptions:        i2c驱动模块，供其他需使用i2c协议的模块例化 | Description: I2C driver for instantiation by modules that use the I2C protocol.
//
//----------------------------------------------------------------------------------------
//****************************************************************************************//

module i2c_dri
    #(// slave address（器件地址），放此处方便参数传递 | Slave device address, placed here to simplify parameter passing.
      parameter   SLAVE_ADDR =  7'b1001000   ,
      parameter   CLK_FREQ   = 26'd50_000_000,   // i2c_dri模块的驱动时钟频率(CLK_FREQ) | Input clock frequency of i2c_dri (CLK_FREQ).
      parameter   I2C_FREQ   = 18'd100_000       // I2C的SCL时钟频率 | I2C SCL clock frequency.
     )(
          //global clock | 全局时钟
          input                clk        ,      // i2c_dri模块的驱动时钟(CLK_FREQ) | Input clock for i2c_dri (CLK_FREQ).
          input                rst_n      ,      // 复位信号 | Reset signal.

          //i2c interface | I2C 接口
          input                i2c_exec   ,      // I2C触发执行信号 | I2C transaction start trigger.
          input                bit_ctrl   ,      // 字地址位控制(16b/8b) | Internal address-width control: 16 bits or 8 bits.
          input                i2c_rh_wl  ,      // I2C读写控制信号 | I2C read/write direction control.
          input        [15:0]  i2c_addr   ,      // I2C器件内地址 | Internal register address of the I2C device.
          input        [ 7:0]  i2c_data_w ,      // I2C要写的数据 | Data to write over I2C.
          output  reg  [ 7:0]  i2c_data_r ,      // I2C读出的数据 | Data read over I2C.
          output  reg          i2c_done   ,      // I2C一次操作完成 | One I2C operation has completed.
          output  reg          scl        ,      // I2C的SCL时钟信号 | I2C SCL clock signal.
          inout                sda        ,      // I2C的SDA信号 | I2C SDA signal.

          //user interface | 用户接口
          output  reg          dri_clk           // 驱动I2C操作的驱动时钟 | Driver clock used to sequence I2C operations.
     );

//localparam define | 局部常量定义
localparam  st_idle     = 8'b0000_0001;          // 空闲状态 | Idle state.
localparam  st_sladdr   = 8'b0000_0010;          // 发送器件地址(slave address) | Transmit the slave device address.
localparam  st_addr16   = 8'b0000_0100;          // 发送16位字地址 | Transmit the 16-bit internal address.
localparam  st_addr8    = 8'b0000_1000;          // 发送8位字地址 | Transmit the 8-bit internal address.
localparam  st_data_wr  = 8'b0001_0000;          // 写数据(8 bit) | Write 8 data bits.
localparam  st_addr_rd  = 8'b0010_0000;          // 发送器件地址读 | Transmit the device address with the read bit.
localparam  st_data_rd  = 8'b0100_0000;          // 读数据(8 bit) | Read 8 data bits.
localparam  st_stop     = 8'b1000_0000;          // 结束I2C操作 | Finish the I2C operation.

//reg define | 寄存器定义
reg            sda_dir     ;                     // I2C数据(SDA)方向控制 | I2C SDA direction control.
reg            sda_out     ;                     // SDA输出信号 | SDA output signal.
reg            st_done     ;                     // 状态结束 | Current state has completed.
reg            wr_flag     ;                     // 写标志 | Write-operation flag.
reg    [ 6:0]  cnt         ;                     // 计数 | Counter.
reg    [ 7:0]  cur_state   ;                     // 状态机当前状态 | Current state of the state machine.
reg    [ 7:0]  next_state  ;                     // 状态机下一状态 | Next state of the state machine.
reg    [15:0]  addr_t      ;                     // 地址 | Address register.
reg    [ 7:0]  data_r      ;                     // 读取的数据 | Received data.
reg    [ 7:0]  data_wr_t   ;                     // I2C需写的数据的临时寄存 | Temporary register for I2C write data.
reg    [ 9:0]  clk_cnt     ;                     // 分频时钟计数 | Clock-divider counter.

//wire define | 连线定义
wire          sda_in      ;                      // SDA输入信号 | SDA input signal.

// dri_clk每经过CLK_DIVIDE个系统时钟翻转一次； | dri_clk toggles after every CLK_DIVIDE system clock cycles;
// 默认参数下CLK_DIVIDE=62，dri_clk约为403.23kHz。 | with the default CLK_DIVIDE=62, dri_clk is approximately 403.23 kHz.
localparam integer CLK_DIVIDE = CLK_FREQ / (I2C_FREQ * 8);

//*****************************************************
//**                    main code | 主逻辑
//*****************************************************

//SDA控制 | SDA control.
assign  sda     = sda_dir ?  sda_out : 1'bz;     // SDA数据输出或高阻 | Drive SDA data or release it to high impedance.
assign  sda_in  = sda ;                          // SDA数据输入 | Read SDA input data.
//生成I2C的SCL的四倍频率的驱动时钟用于驱动i2c的操作 | Generate a driver clock at four times the I2C SCL frequency to sequence I2C operations.
always @(posedge clk or negedge rst_n) begin
    if(rst_n == 1'b0) begin
        dri_clk <=  1'b1;
        clk_cnt <= 10'd0;
    end
    else if(clk_cnt == CLK_DIVIDE - 1) begin
        clk_cnt <= 10'd0;
        dri_clk <= ~dri_clk;
    end
    else
        clk_cnt <= clk_cnt + 10'b1;
end

//(三段式状态机)同步时序描述状态转移 | Three-process state machine: sequential logic updates the current state.
always @(posedge dri_clk or negedge rst_n) begin
    if(rst_n == 1'b0)
        cur_state <= st_idle;
    else
        cur_state <= next_state;
end

//组合逻辑判断状态转移条件 | Combinational logic evaluates state-transition conditions.
always @( * ) begin
//    next_state = st_idle; | 注释掉的默认状态赋值示例 / Commented-out default-state assignment example.
    case(cur_state)
        st_idle: begin                            // 空闲状态 | Idle state.
           if(i2c_exec) begin
               next_state = st_sladdr;
           end
           else
               next_state = st_idle;
        end
        st_sladdr: begin
            if(st_done) begin
                if(bit_ctrl)                      // 判断是16位还是8位字地址 | Select a 16-bit or 8-bit internal address.
                   next_state = st_addr16;
                else
                   next_state = st_addr8 ;
            end
            else
                next_state = st_sladdr;
        end
        st_addr16: begin                          // 写16位字地址 | Write the 16-bit internal address.
            if(st_done) begin
                next_state = st_addr8;
            end
            else begin
                next_state = st_addr16;
            end
        end
        st_addr8: begin                           // 8位字地址 | 8-bit internal address.
            if(st_done) begin
                if(wr_flag==1'b0)                 // 读写判断 | Check the read/write direction.
                    next_state = st_data_wr;
                else
                    next_state = st_addr_rd;
            end
            else begin
                next_state = st_addr8;
            end
        end
        st_data_wr: begin                         // 写数据(8 bit) | Write 8 data bits.
            if(st_done)
                next_state = st_stop;
            else
                next_state = st_data_wr;
        end
        st_addr_rd: begin                         // 写地址以进行读数据 | Write the address before reading data.
            if(st_done) begin
                next_state = st_data_rd;
            end
            else begin
                next_state = st_addr_rd;
            end
        end
        st_data_rd: begin                         // 读取数据(8 bit) | Read 8 data bits.
            if(st_done)
                next_state = st_stop;
            else
                next_state = st_data_rd;
        end
        st_stop: begin                            // 结束I2C操作 | Finish the I2C operation.
            if(st_done)
                next_state = st_idle;
            else
                next_state = st_stop ;
        end
        default: next_state= st_idle;
    endcase
end

//时序电路描述状态输出 | Sequential logic generates state outputs.
always @(posedge dri_clk or negedge rst_n) begin
    //复位初始化 | Initialize on reset.
    if(rst_n == 1'b0) begin
        scl        <= 1'b1;
        sda_out    <= 1'b1;
        sda_dir    <= 1'b1;
        i2c_done   <= 1'b0;
        cnt        <= 1'b0;
        st_done    <= 1'b0;
        data_r     <= 1'b0;
        i2c_data_r <= 1'b0;
        wr_flag    <= 1'b0;
        addr_t     <= 1'b0;
        data_wr_t  <= 1'b0;
    end
    else begin
        st_done <= 1'b0 ;
        cnt     <= cnt +1'b1 ;
        case(cur_state)
             st_idle: begin                             // 空闲状态 | Idle state.
                scl     <= 1'b1;
                sda_out <= 1'b1;
                sda_dir <= 1'b1;
                i2c_done<= 1'b0;
                cnt     <= 7'b0;
                if(i2c_exec) begin
                    wr_flag   <= i2c_rh_wl ;
                    addr_t    <= i2c_addr  ;
                    data_wr_t <= i2c_data_w;
                end
            end
            st_sladdr: begin                            // 写地址(器件地址和字地址) | Write the device address and internal address.
                case(cnt)
                    7'd1 : sda_out <= 1'b0;             // 开始I2C | Generate I2C START.
                    7'd3 : scl <= 1'b0;
                    7'd4 : sda_out <= SLAVE_ADDR[6];    // 传送器件地址 | Transmit the device address.
                    7'd5 : scl <= 1'b1;
                    7'd7 : scl <= 1'b0;
                    7'd8 : sda_out <= SLAVE_ADDR[5];
                    7'd9 : scl <= 1'b1;
                    7'd11: scl <= 1'b0;
                    7'd12: sda_out <= SLAVE_ADDR[4];
                    7'd13: scl <= 1'b1;
                    7'd15: scl <= 1'b0;
                    7'd16: sda_out <= SLAVE_ADDR[3];
                    7'd17: scl <= 1'b1;
                    7'd19: scl <= 1'b0;
                    7'd20: sda_out <= SLAVE_ADDR[2];
                    7'd21: scl <= 1'b1;
                    7'd23: scl <= 1'b0;
                    7'd24: sda_out <= SLAVE_ADDR[1];
                    7'd25: scl <= 1'b1;
                    7'd27: scl <= 1'b0;
                    7'd28: sda_out <= SLAVE_ADDR[0];
                    7'd29: scl <= 1'b1;
                    7'd31: scl <= 1'b0;
                    7'd32: sda_out <= 1'b0;              // 0:写 | 0 selects write.
                    7'd33: scl <= 1'b1;
                    7'd35: scl <= 1'b0;
                    7'd36: begin
                        sda_dir <= 1'b0;                 // 从机应答 | Slave acknowledgment.
                        sda_out <= 1'b1;
                    end
                    7'd37: scl     <= 1'b1;
                    7'd38: st_done <= 1'b1;
                    7'd39: begin
                        scl <= 1'b0;
                        cnt <= 1'b0;
                    end
                    default :  ;
                endcase
            end
            st_addr16: begin
                case(cnt)
                    7'd0 : begin
                        sda_dir <= 1'b1 ;
                        sda_out <= addr_t[15];           // 传送字地址 | Transmit the internal address.
                    end
                    7'd1 : scl <= 1'b1;
                    7'd3 : scl <= 1'b0;
                    7'd4 : sda_out <= addr_t[14];
                    7'd5 : scl <= 1'b1;
                    7'd7 : scl <= 1'b0;
                    7'd8 : sda_out <= addr_t[13];
                    7'd9 : scl <= 1'b1;
                    7'd11: scl <= 1'b0;
                    7'd12: sda_out <= addr_t[12];
                    7'd13: scl <= 1'b1;
                    7'd15: scl <= 1'b0;
                    7'd16: sda_out <= addr_t[11];
                    7'd17: scl <= 1'b1;
                    7'd19: scl <= 1'b0;
                    7'd20: sda_out <= addr_t[10];
                    7'd21: scl <= 1'b1;
                    7'd23: scl <= 1'b0;
                    7'd24: sda_out <= addr_t[9];
                    7'd25: scl <= 1'b1;
                    7'd27: scl <= 1'b0;
                    7'd28: sda_out <= addr_t[8];
                    7'd29: scl <= 1'b1;
                    7'd31: scl <= 1'b0;
                    7'd32: begin
                        sda_dir <= 1'b0;                 // 从机应答 | Slave acknowledgment.
                        sda_out <= 1'b1;
                    end
                    7'd33: scl     <= 1'b1;
                    7'd34: st_done <= 1'b1;
                    7'd35: begin
                        scl <= 1'b0;
                        cnt <= 1'b0;
                    end
                    default :  ;
                endcase
            end
            st_addr8: begin
                case(cnt)
                    7'd0: begin
                       sda_dir <= 1'b1 ;
                       sda_out <= addr_t[7];            // 字地址 | Internal address.
                    end
                    7'd1 : scl <= 1'b1;
                    7'd3 : scl <= 1'b0;
                    7'd4 : sda_out <= addr_t[6];
                    7'd5 : scl <= 1'b1;
                    7'd7 : scl <= 1'b0;
                    7'd8 : sda_out <= addr_t[5];
                    7'd9 : scl <= 1'b1;
                    7'd11: scl <= 1'b0;
                    7'd12: sda_out <= addr_t[4];
                    7'd13: scl <= 1'b1;
                    7'd15: scl <= 1'b0;
                    7'd16: sda_out <= addr_t[3];
                    7'd17: scl <= 1'b1;
                    7'd19: scl <= 1'b0;
                    7'd20: sda_out <= addr_t[2];
                    7'd21: scl <= 1'b1;
                    7'd23: scl <= 1'b0;
                    7'd24: sda_out <= addr_t[1];
                    7'd25: scl <= 1'b1;
                    7'd27: scl <= 1'b0;
                    7'd28: sda_out <= addr_t[0];
                    7'd29: scl <= 1'b1;
                    7'd31: scl <= 1'b0;
                    7'd32: begin
                        sda_dir <= 1'b0;                // 从机应答 | Slave acknowledgment.
                        sda_out <= 1'b1;
                    end
                    7'd33: scl     <= 1'b1;
                    7'd34: st_done <= 1'b1;
                    7'd35: begin
                        scl <= 1'b0;
                        cnt <= 1'b0;
                    end
                    default :  ;
                endcase
            end
            st_data_wr: begin                          // 写数据(8 bit) | Write 8 data bits.
                case(cnt)
                    7'd0: begin
                        sda_out <= data_wr_t[7];        // I2C写8位数据 | Write 8 bits over I2C.
                        sda_dir <= 1'b1;
                    end
                    7'd1 : scl <= 1'b1;
                    7'd3 : scl <= 1'b0;
                    7'd4 : sda_out <= data_wr_t[6];
                    7'd5 : scl <= 1'b1;
                    7'd7 : scl <= 1'b0;
                    7'd8 : sda_out <= data_wr_t[5];
                    7'd9 : scl <= 1'b1;
                    7'd11: scl <= 1'b0;
                    7'd12: sda_out <= data_wr_t[4];
                    7'd13: scl <= 1'b1;
                    7'd15: scl <= 1'b0;
                    7'd16: sda_out <= data_wr_t[3];
                    7'd17: scl <= 1'b1;
                    7'd19: scl <= 1'b0;
                    7'd20: sda_out <= data_wr_t[2];
                    7'd21: scl <= 1'b1;
                    7'd23: scl <= 1'b0;
                    7'd24: sda_out <= data_wr_t[1];
                    7'd25: scl <= 1'b1;
                    7'd27: scl <= 1'b0;
                    7'd28: sda_out <= data_wr_t[0];
                    7'd29: scl <= 1'b1;
                    7'd31: scl <= 1'b0;
                    7'd32: begin
                        sda_dir <= 1'b0;                // 从机应答 | Slave acknowledgment.
                        sda_out <= 1'b1;
                    end
                    7'd33: scl <= 1'b1;
                    7'd34: st_done <= 1'b1;
                    7'd35: begin
                        scl  <= 1'b0;
                        cnt  <= 1'b0;
                    end
                    default  :  ;
                endcase
            end
            st_addr_rd: begin                           // 写地址以进行读数据 | Write the address before reading data.
                case(cnt)
                    7'd0 : begin
                        sda_dir <= 1'b1;
                        sda_out <= 1'b1;
                    end
                    7'd1 : scl <= 1'b1;
                    7'd2 : sda_out <= 1'b0;             // 重新开始 | Generate repeated START.
                    7'd3 : scl <= 1'b0;
                    7'd4 : sda_out <= SLAVE_ADDR[6];    // 传送器件地址 | Transmit the device address.
                    7'd5 : scl <= 1'b1;
                    7'd7 : scl <= 1'b0;
                    7'd8 : sda_out <= SLAVE_ADDR[5];
                    7'd9 : scl <= 1'b1;
                    7'd11: scl <= 1'b0;
                    7'd12: sda_out <= SLAVE_ADDR[4];
                    7'd13: scl <= 1'b1;
                    7'd15: scl <= 1'b0;
                    7'd16: sda_out <= SLAVE_ADDR[3];
                    7'd17: scl <= 1'b1;
                    7'd19: scl <= 1'b0;
                    7'd20: sda_out <= SLAVE_ADDR[2];
                    7'd21: scl <= 1'b1;
                    7'd23: scl <= 1'b0;
                    7'd24: sda_out <= SLAVE_ADDR[1];
                    7'd25: scl <= 1'b1;
                    7'd27: scl <= 1'b0;
                    7'd28: sda_out <= SLAVE_ADDR[0];
                    7'd29: scl <= 1'b1;
                    7'd31: scl <= 1'b0;
                    7'd32: sda_out <= 1'b1;             // 1:读 | 1 selects read.
                    7'd33: scl <= 1'b1;
                    7'd35: scl <= 1'b0;
                    7'd36: begin
                        sda_dir <= 1'b0;                // 从机应答 | Slave acknowledgment.
                        sda_out <= 1'b1;
                    end
                    7'd37: scl     <= 1'b1;
                    7'd38: st_done <= 1'b1;
                    7'd39: begin
                        scl <= 1'b0;
                        cnt <= 1'b0;
                    end
                    default : ;
                endcase
            end
            st_data_rd: begin                          // 读取数据(8 bit) | Read 8 data bits.
                case(cnt)
                    7'd0: sda_dir <= 1'b0;
                    7'd1: begin
                        data_r[7] <= sda_in;
                        scl       <= 1'b1;
                    end
                    7'd3: scl  <= 1'b0;
                    7'd5: begin
                        data_r[6] <= sda_in ;
                        scl       <= 1'b1   ;
                    end
                    7'd7: scl  <= 1'b0;
                    7'd9: begin
                        data_r[5] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd11: scl  <= 1'b0;
                    7'd13: begin
                        data_r[4] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd15: scl  <= 1'b0;
                    7'd17: begin
                        data_r[3] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd19: scl  <= 1'b0;
                    7'd21: begin
                        data_r[2] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd23: scl  <= 1'b0;
                    7'd25: begin
                        data_r[1] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd27: scl  <= 1'b0;
                    7'd29: begin
                        data_r[0] <= sda_in;
                        scl       <= 1'b1  ;
                    end
                    7'd31: scl  <= 1'b0;
                    7'd32: begin
                        sda_dir <= 1'b1;              // 非应答 | No acknowledgment (NACK).
                        sda_out <= 1'b1;
                    end
                    7'd33: scl     <= 1'b1;
                    7'd34: st_done <= 1'b1;
                    7'd35: begin
                        scl <= 1'b0;
                        cnt <= 1'b0;
                        i2c_data_r <= data_r;
                    end
                    default  :  ;
                endcase
            end
            st_stop: begin                            // 结束I2C操作 | Finish the I2C operation.
                case(cnt)
                    7'd0: begin
                        sda_dir <= 1'b1;              // 结束I2C | Generate I2C STOP.
                        sda_out <= 1'b0;
                    end
                    7'd1 : scl     <= 1'b1;
                    7'd3 : sda_out <= 1'b1;
                    7'd15: st_done <= 1'b1;
                    7'd16: begin
                        cnt      <= 1'b0;
                        i2c_done <= 1'b1;             // 向上层模块传递I2C结束信号 | Notify the upper-level module that the I2C transaction has finished.
                    end
                    default  : ;
                endcase
            end
        endcase
    end
end

endmodule
