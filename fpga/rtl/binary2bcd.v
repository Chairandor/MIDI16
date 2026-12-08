//****************************************Copyright (c)***********************************// | 版权声明 / Copyright notice
//原子哥在线教学平台：www.yuanzige.com | ALIENTEK online learning platform: www.yuanzige.com
//技术支持：http://www.openedv.com/forum.php | Technical support: http://www.openedv.com/forum.php
//淘宝店铺：https://zhengdianyuanzi.tmall.com | Taobao store: https://zhengdianyuanzi.tmall.com
//关注微信公众平台微信号："正点原子"，免费获取ZYNQ & FPGA & STM32 & LINUX资料。 | Follow the ALIENTEK WeChat account for free ZYNQ, FPGA, STM32, and LINUX materials.
//版权所有，盗版必究。 | All rights reserved; unauthorized copying is prohibited.
//Copyright(C) 正点原子 2023-2033 | 版权所有：正点原子 / Copyright (C) ALIENTEK 2023-2033
//All rights reserved | 保留所有权利。
//----------------------------------------------------------------------------------------
// File name:           binary2bcd | 文件名：binary2bcd
// Created by:          正点原子 | 作者 / Created by: ALIENTEK
// Created date:        2022年11月27日14:52:46 | Created on 2022-11-27 at 14:52:46.
// Version:             V1.0 | 版本：V1.0
// Descriptions:        二进制转BCD码 | Description: binary-to-BCD conversion.
//
//----------------------------------------------------------------------------------------
//****************************************************************************************//

module binary2bcd(
     input   wire             sys_clk,
     input   wire             sys_rst_n,
     input   wire    [19:0]   data,
     
     output  reg     [23:0]   bcd_data        //显示的值 | Value to display.
 );
 //parameter define | 参数定义
 parameter   CNT_SHIFT_NUM = 7'd20;  			//由data的位宽决定 | Determined by the bit width of data.
//reg define | 寄存器定义
reg [6:0]       cnt_shift;         				//移位判断计数器 | Shift-and-check counter.
reg [43:0]      data_shift;        				//移位判断数据寄存器， | Shift-and-check data register.
reg             shift_flag;        				//移位判断标志信号 | Shift-and-check phase flag.

//*****************************************************
//**                    main code | 主逻辑
//*****************************************************

//cnt_shift计数 | Count with cnt_shift.
always@(posedge sys_clk or negedge sys_rst_n)begin
    if(!sys_rst_n)
        cnt_shift <= 7'd0;
    else if((cnt_shift == CNT_SHIFT_NUM + 1) && (shift_flag))
        cnt_shift <= 7'd0;
    else if(shift_flag)
        cnt_shift <= cnt_shift + 1'b1;
    else
        cnt_shift <= cnt_shift;
end

//data_shift 计数器为0时赋初值，计数器为1~CNT_SHIFT_NUM时进行移位操作 | Initialize data_shift when the counter is 0; shift when it is 1 through CNT_SHIFT_NUM.
always@(posedge sys_clk or negedge sys_rst_n)begin
    if(!sys_rst_n)
        data_shift <= 44'd0;
    else if(cnt_shift == 7'd0)
        data_shift <= {24'b0,data};
    else if((cnt_shift <= CNT_SHIFT_NUM)&&(!shift_flag))begin
        data_shift[23:20] <= (data_shift[23:20] > 4) 
        ? (data_shift[23:20] + 2'd3):(data_shift[23:20]);
        data_shift[27:24] <= (data_shift[27:24] > 4) 
        ? (data_shift[27:24] + 2'd3):(data_shift[27:24]);
        data_shift[31:28] <= (data_shift[31:28] > 4) 
        ? (data_shift[31:28] + 2'd3):(data_shift[31:28]);
        data_shift[35:32] <= (data_shift[35:32] > 4) 
        ? (data_shift[35:32] + 2'd3):(data_shift[35:32]);
        data_shift[39:36] <= (data_shift[39:36] > 4) 
        ? (data_shift[39:36] + 2'd3):(data_shift[39:36]);
        data_shift[43:40] <= (data_shift[43:40] > 4) 
        ? (data_shift[43:40] + 2'd3):(data_shift[43:40]);
        end
    else if((cnt_shift <= CNT_SHIFT_NUM)&&(shift_flag))
        data_shift <= data_shift << 1;
    else
        data_shift <= data_shift;
end

//shift_flag 移位判断标志信号，用于控制移位判断的先后顺序 | shift_flag controls the order of the shift and check phases.
always@(posedge sys_clk or negedge sys_rst_n)begin
    if(!sys_rst_n)
        shift_flag <= 1'b0;
    else
        shift_flag <= ~shift_flag;
end

//当计数器等于CNT_SHIFT_NUM时，移位判断操作完成，整体输出 | When the counter reaches CNT_SHIFT_NUM, shifting and checking finish and the full result is output.
always@(posedge sys_clk or negedge sys_rst_n)begin
    if(!sys_rst_n)
        bcd_data <= 24'd0;
    else if(cnt_shift == CNT_SHIFT_NUM + 1)
        bcd_data <= data_shift[43:20];
    else
        bcd_data <= bcd_data;
end

endmodule

