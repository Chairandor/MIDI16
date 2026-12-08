`timescale 1ns/1ps
module tb_pad_keys;
reg clk=0;
always #10 clk=~clk;
reg rst_n=0, rxd=1;
reg [3:0] key_n=4'hf;
wire txd, byte_done;
wire [7:0] rx_byte;
wire sda;
pullup(sda);

touch_music_top dut(
 .clk(clk),.rst_n(rst_n),.key0(key_n[0]),.key1(key_n[1]),
 .key2(key_n[2]),.key3(key_n[3]),.uart_rxd(rxd),.uart_txd(txd),.sda(sda),
 .seg_sel(),.seg_led(),.mux(),.i2c_scl()
);
defparam dut.u_key_debounce.CNT_MAX=20'd5;
defparam dut.u_more_keys.CNT_MAX=20'd5;
uart_rx #(.CLK_FREQ(50_000_000),.UART_BPS(115_200)) rx(
 .clk(clk),.rst_n(rst_n),.uart_rxd(txd),.uart_rx_done(byte_done),.uart_rx_data(rx_byte)
);

integer index=0, length=0, acks=0;
integer reported[0:3];
reg [7:0] kind, checksum, data_byte;
always @(posedge clk) if(byte_done)begin
 case(index)
  0: if(rx_byte!=8'ha5) $fatal(1,"bad frame header");
  1: if(rx_byte!=8'h5a) $fatal(1,"bad frame sync");
  2: begin kind=rx_byte;checksum=rx_byte;end
  3: length=rx_byte;
  5: data_byte=rx_byte;
 endcase
 if(index>=3)checksum=checksum ^ rx_byte;
 if(index==length+5)begin
  if(checksum!=0)$fatal(1,"bad frame checksum");
  if(kind==8'h93)begin
   if(length!=1 || data_byte!=1)$fatal(1,"bad capability");
   acks=acks+1;
  end
  if(kind==8'h92)begin
   if(length!=1 || data_byte>=4)$fatal(1,"bad KEY packet");
   reported[data_byte]=reported[data_byte]+1;
  end
  index=0;
 end else index=index+1;
end

task command(input [7:0] value);
 integer bit_number;
 begin
  rxd=0;repeat(434)@(negedge clk);
  for(bit_number=0;bit_number<8;bit_number=bit_number+1)begin
   rxd=value[bit_number];repeat(434)@(negedge clk);
  end
  rxd=1;repeat(434)@(negedge clk);
 end
endtask

integer i;
initial begin
 for(i=0;i<4;i=i+1)reported[i]=0;
 repeat(4)@(negedge clk);rst_n=1;
 repeat(150000)@(negedge clk);
 key_n=4'b1110;repeat(30)@(negedge clk);key_n=4'hf;
 repeat(40000)@(negedge clk);
 if(reported[0]!=0)$fatal(1,"KEY sent before opt-in");

 command(8'hb6);
 repeat(170000)@(negedge clk);
 if(acks!=1)$fatal(1,"missing capability ACK (UART RX %h, controls %b, pending %b, TX state %d, index %d)",
  dut.uart_rx_data,dut.workstation_enabled,dut.u_music_packets.capability_pending,
  dut.u_music_packets.state,index);
 key_n=4'h0;repeat(150000)@(negedge clk);
 for(i=0;i<4;i=i+1)if(reported[i]!=1)$fatal(1,"simultaneous KEY or held repeat: %d",i);
 key_n=4'hf;repeat(30)@(negedge clk);
 key_n=4'b1011;repeat(40000)@(negedge clk);
 key_n=4'hf;repeat(30)@(negedge clk);
 if(reported[2]!=2)$fatal(1,"subsequent KEY2 was lost");

 command(8'hb7);
 key_n=4'h0;repeat(140000)@(negedge clk);
 if(reported[0]!=1 || reported[1]!=1 || reported[2]!=2 || reported[3]!=1)
  $fatal(1,"KEY sent after disabling desktop controls");
 $display("PASS: physical key inputs, debounce, concurrent presses, single-shot hold and UART opt-in");
 $finish;
end
endmodule
