module key_debounce(
    input       clk         ,   //50MHz系统时钟 | 50 MHz system clock.
    input       rst_n       ,
    
    input       key0        ,
    input       key1        ,
    
    output reg  key0_filter ,
    output reg  key1_filter 
);
    
parameter CNT_MAX = 20'd1_000_000; //50MHz下计时约20ms | Approximately 20 ms at 50 MHz.

reg [19:0] cnt0;
reg [19:0] cnt1;
reg key0_d0;    //按键0第一级同步值，较新的采样 | First synchronizer stage for button 0; the newer sample.
reg key0_d1;    //按键0第二级同步值，较旧的采样 | Second synchronizer stage for button 0; the older sample.
reg key1_d0;    
reg key1_d1;
    

always @(posedge clk or negedge rst_n)begin
    if(!rst_n)begin
        key0_d0 <=1 ;
        key0_d1 <=1 ;
        key1_d0 <=1 ;
        key1_d1 <=1 ;
    end
    else begin                  //key0_d0 <=key;key0_d1 <=key0_d0;两个操作时同时处理的而非顺序处理的 | The key0_d0 and key0_d1 nonblocking assignments update concurrently, not sequentially.
        key0_d0 <=key0;
        key0_d1 <=key0_d0;
        key1_d0 <=key1;
        key1_d1 <=key1_d0;
    end
end

always @(posedge clk or negedge rst_n)begin
    if(!rst_n)begin
        cnt0 <= 0;
        cnt1 <= 0;
    end
    else begin
        if(key0_d0 != key0_d1)
            cnt0 <= CNT_MAX;
        else begin
            if(cnt0 > 20'd0)
                cnt0 <= cnt0 - 20'd1;
            else
                cnt0 <= 0;
        end
        if(key1_d0 != key1_d1)
            cnt1 <= CNT_MAX;
        else begin
            if(cnt1 > 20'd0)
                cnt1 <= cnt1 - 20'd1;
            else
                cnt1 <= 0;
        end 
    end
end    


always @(posedge clk or negedge rst_n)begin
    if(!rst_n)begin
        key0_filter <= 1;
        key1_filter <= 1;
    end
    else begin
        if(cnt0 == 20'd1)begin
            key0_filter <= key0_d1;
        end
        if(cnt1 == 20'd1)begin
            key1_filter <= key1_d1;
    end
    end
end
    
endmodule
