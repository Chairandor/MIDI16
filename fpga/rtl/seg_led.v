//****************************************Copyright (c)***********************************// | 版权声明 / Copyright notice
//原子哥在线教学平台：www.yuanzige.com | ALIENTEK online learning platform: www.yuanzige.com
//技术支持：http://www.openedv.com/forum.php | Technical support: http://www.openedv.com/forum.php
//淘宝店铺：https://zhengdianyuanzi.tmall.com | Taobao store: https://zhengdianyuanzi.tmall.com
//关注微信公众平台微信号："正点原子"，免费获取ZYNQ & FPGA & STM32 & LINUX资料。 | Follow the ALIENTEK WeChat account for free ZYNQ, FPGA, STM32, and LINUX materials.
//版权所有，盗版必究。 | All rights reserved; unauthorized copying is prohibited.
//Copyright(C) 正点原子 2023-2033 | 版权所有：正点原子 / Copyright (C) ALIENTEK 2023-2033
//All rights reserved | 保留所有权利。
//----------------------------------------------------------------------------------------
// File name:           seg_led | 文件名：seg_led
// Created by:          正点原子 | 作者 / Created by: ALIENTEK
// Created date:        2022年11月27日14:52:46 | Created on 2022-11-27 at 14:52:46.
// Version:             V1.0 | 版本：V1.0
// Descriptions:        数码管动态显示模块 | Description: multiplexed seven-segment display driver.
//
//----------------------------------------------------------------------------------------
//****************************************************************************************//

module seg_led(
    input                   clk    ,   //时钟信号 | Clock signal.
    input                   rst_n  ,  //复位信号 | Reset signal.

    input         [19:0]  data   , //6位数码管要显示的数值 | Value to display on the six-digit seven-segment display.
    input         [5:0]   point  , //小数点具体显示的位置,从高到低,高电平有效 | Decimal-point positions from high to low digits; active high at this interface.
    input                   en     , //数码管使能信号 | Seven-segment display enable.
    input                   sign   , //符号位（高电平显示"-"号） | Sign control: a high level displays the minus sign.

    output   reg  [5:0]   seg_sel,  //数码管位选，最左侧数码管为最高位 | Digit selects; the leftmost display digit is the most significant.
    output   reg  [7:0]   seg_led  //数码管段选 | Seven-segment segment-select outputs.
    );

//parameter define | 参数定义
localparam  MAX_NUM  = 50000 ; //计数1ms所需的计数值 | Count required for a 1 ms interval.

//reg define | 寄存器定义
reg    [23:0]      bcd_data_t    ;     //24位bcd码寄存器 | 24-bit BCD register.
reg    [15:0]      cnt_1ms       ;      //数码管动态显示计数器 | Multiplexed display scan counter.
reg                  cnt_1ms_flag  ;    //标志信号（标志着cnt_1ms计数达1ms） | Flag indicating that cnt_1ms has reached 1 ms.
reg    [2:0]        cnt_sel       ;       //数码管位选计数器 | Digit-select scan counter.
reg    [3:0]        bcd_data_disp ;  //当前数码管显示的数据 | Data for the currently selected display digit.
reg                  dot_disp      ;     //当前数码管显示的小数点 | Decimal point for the currently selected digit.
                                 
//wire define | 连线定义
wire   [23:0]      bcd_data      ; //24位bcd码 | 24-bit BCD value.

//*****************************************************
//**                    main code | 主逻辑
//*****************************************************


//将20位2进制数转换为8421bcd码(即使用4位二进制数表示1位十进制数） | Convert a 20-bit binary value to 8421 BCD: four binary bits represent each decimal digit.
always @ (posedge clk or negedge rst_n) begin
    if (!rst_n)
        bcd_data_t <= 24'b0;
    else begin
        if (bcd_data[23:20] || point[5]) //如果显示数据为6位十进制数 | If the displayed value has six decimal digits.
            bcd_data_t <= bcd_data; //所有位数的数码管都赋值 | Assign all display digits.
        else if(bcd_data[19:16] || point[4]) begin//如果显示数据为5位十进制数，则给低5位数码管赋值 | For a five-digit decimal value, assign the lower five digits.
			   bcd_data_t[19:0] <= bcd_data[19:0];
            if(sign)                    
                bcd_data_t[23:20] <= 4'd11; //如果需要显示负号，则最高位（第6位）为符号位 | If a minus sign is needed, the sixth (highest) digit is the sign.
            else
                bcd_data_t[23:20] <= 4'd10; //不需要显示负号时，则第6位不显示任何字符 | If no minus sign is needed, blank the sixth digit.
        end
        else if (bcd_data[15:12] || point[3]) begin
            bcd_data_t[15:0] <= bcd_data[15:0];
            bcd_data_t[23:20] <= 4'd10; //第6位不显示任何字符 | Blank the sixth digit.
            if(sign)             //如果需要显示负号，则最高位（第5位）为符号位 | If a minus sign is needed, the fifth (highest used) digit is the sign.
                bcd_data_t[19:16] <= 4'd11;
            else                 //不需要显示负号时，则第5位不显示任何字符 | If no minus sign is needed, blank the fifth digit.
                bcd_data_t[19:16] <= 4'd10;
        end
        else if (bcd_data[11:8] || point[2]) begin
            bcd_data_t[11:0] <= bcd_data[11:0];
                             //第6、5位不显示任何字符 | Blank the sixth and fifth digits.
            bcd_data_t[23:16] <= {2{4'd10}};
            if(sign)         //如果需要显示负号，则最高位（第4位）为符号位 | If a minus sign is needed, the fourth (highest used) digit is the sign.
                bcd_data_t[15:12] <= 4'd11;
            else             //不需要显示负号时，则第4位不显示任何字符 | If no minus sign is needed, blank the fourth digit.
                bcd_data_t[15:12] <= 4'd10;
        end        
        else if (bcd_data[7:4] || point[1]) begin
            bcd_data_t[7:0] <= bcd_data[7:0];
                         //第6、5、4位不显示任何字符 | Blank the sixth, fifth, and fourth digits.
            bcd_data_t[23:12] <= {3{4'd10}};
            if(sign)     //如果需要显示负号，则最高位（第3位）为符号位 | If a minus sign is needed, the third (highest used) digit is the sign.
                bcd_data_t[11:8]  <= 4'd11;
            else         //不需要显示负号时，则第3位不显示任何字符 | If no minus sign is needed, blank the third digit.
                bcd_data_t[11:8] <=  4'd10;
        end        
        else begin
            bcd_data_t[3:0] <= bcd_data[3:0];
                         //第6、5位不显示任何字符 | Blank the sixth and fifth digits.
            bcd_data_t[23:8] <= {4{4'd10}};
            if(sign)     //如果需要显示负号，则最高位（第2位）为符号位 | If a minus sign is needed, the second (highest used) digit is the sign.
                bcd_data_t[7:4] <= 4'd11;
            else         //不需要显示负号时，则第2位不显示任何字符 | If no minus sign is needed, blank the second digit.
                bcd_data_t[7:4] <= 4'd10;
        end
    end 
end

//每当计数器对数码管驱动时钟计数时间达1ms，输出一个时钟周期的脉冲信号 | Generate a one-clock-cycle pulse whenever the display driver counter reaches a 1 ms interval.
always @ (posedge clk or negedge rst_n) begin
    if (rst_n == 1'b0) begin
        cnt_1ms <= 16'b0;
        cnt_1ms_flag <= 1'b0;
     end
    else if (cnt_1ms < MAX_NUM - 1'b1) begin
        cnt_1ms <= cnt_1ms + 16'b1;
        cnt_1ms_flag <= 1'b0;
     end
    else begin
        cnt_1ms <= 16'b0;
        cnt_1ms_flag <= 1'b1;
     end
end

//cnt_sel从0计数到5，用于选择当前处于显示状态的数码管 | cnt_sel counts from 0 to 5 to select the currently active digit.
always @ (posedge clk or negedge rst_n) begin
    if (rst_n == 1'b0)
        cnt_sel <= 3'b0;
    else if(cnt_1ms_flag) begin
        if(cnt_sel < 3'd5)
            cnt_sel <= cnt_sel + 3'b1;
        else
            cnt_sel <= 3'b0;
    end
    else
        cnt_sel <= cnt_sel;
end

//控制数码管位选信号，使6位数码管轮流显示 | Control digit selects so all six digits are displayed in turn.
always @ (posedge clk or negedge rst_n) begin
    if(!rst_n) begin
        seg_sel  <= 6'b111111;              //位选信号低电平有效 | Digit-select signals are active low.
        bcd_data_disp <= 4'b0;
		  dot_disp <= 1'b1;                   //共阳极数码管，低电平导通 | Common-anode display: a low level turns a segment on.
    end
    else begin
        if(en) begin
            case (cnt_sel)
                3'd0 :begin
                    seg_sel  <= 6'b111110;  //显示数码管最低位 | Display the least significant digit.
                    bcd_data_disp <= bcd_data_t[3:0] ;  //显示的数据 | Data to display.
						  dot_disp <= ~point[0];
                end
                3'd1 :begin
                    seg_sel  <= 6'b111101;  //显示数码管第1位 | Display digit 1.
                    bcd_data_disp <= bcd_data_t[7:4] ;
						  dot_disp <= ~point[1];
                end
                3'd2 :begin
                    seg_sel  <= 6'b111011;  //显示数码管第2位 | Display digit 2.
                    bcd_data_disp <= bcd_data_t[11:8];
						  dot_disp <= ~point[2];
                end
                3'd3 :begin
                    seg_sel  <= 6'b110111;  //显示数码管第3位 | Display digit 3.
                    bcd_data_disp <= bcd_data_t[15:12];
						  dot_disp <= ~point[3];
                end
                3'd4 :begin
                    seg_sel  <= 6'b101111;  //显示数码管第4位 | Display digit 4.
                    bcd_data_disp <= bcd_data_t[19:16];
						  dot_disp <= ~point[4];
                end
                3'd5 :begin
                    seg_sel  <= 6'b011111;  //显示数码管最高位 | Display the most significant digit.
                    bcd_data_disp <= bcd_data_t[23:20];
						  dot_disp <= ~point[5];
                end
                default :begin
                    seg_sel  <= 6'b111111;
                    bcd_data_disp <= 4'b0;
						  dot_disp <= 1;
                end
            endcase
        end
        else begin
            seg_sel  <= 6'b111111;          //使能信号为0时，所有数码管均不显示 | When enable is 0, blank all display digits.
            bcd_data_disp <= 4'b0;
				dot_disp <= 1;
        end
    end
end

//控制数码管段选信号，显示字符 | Control segment selects to display a character.
always @ (posedge clk or negedge rst_n) begin
    if (!rst_n)
        seg_led <= 8'hff;
    else begin
        case (bcd_data_disp)
            4'd0 : seg_led <= {dot_disp,7'b1000000}; //显示数字 0 | Display digit 0.
            4'd1 : seg_led <= {dot_disp,7'b1111001}; //显示数字 1 | Display digit 1.
            4'd2 : seg_led <= {dot_disp,7'b0100100}; //显示数字 2 | Display digit 2.
            4'd3 : seg_led <= {dot_disp,7'b0110000}; //显示数字 3 | Display digit 3.
            4'd4 : seg_led <= {dot_disp,7'b0011001}; //显示数字 4 | Display digit 4.
            4'd5 : seg_led <= {dot_disp,7'b0010010}; //显示数字 5 | Display digit 5.
            4'd6 : seg_led <= {dot_disp,7'b0000010}; //显示数字 6 | Display digit 6.
            4'd7 : seg_led <= {dot_disp,7'b1111000}; //显示数字 7 | Display digit 7.
            4'd8 : seg_led <= {dot_disp,7'b0000000}; //显示数字 8 | Display digit 8.
            4'd9 : seg_led <= {dot_disp,7'b0010000}; //显示数字 9 | Display digit 9.
            4'd10: seg_led <= 8'b11111111;         //不显示任何字符 | Blank the digit.
            4'd11: seg_led <= 8'b10111111;         //显示负号(-) | Display the minus sign (-).
            default:seg_led <= 8'hff;
        endcase
    end
end

//例化二进制转BCD模块 | Instantiate the binary-to-BCD converter.
binary2bcd u_binary2bcd(  
    .sys_clk        (clk     ),
    .sys_rst_n     (rst_n   ),
                
    .data            (data    ),
    .bcd_data     (bcd_data)
    );

endmodule 

