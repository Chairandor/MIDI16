`timescale 1ns/1ps
module tb_fifo;
reg clk=0;always #5 clk=~clk;
reg rst_n=0,blocked=1,produce=0,event_valid=0;
reg[31:0]event_data=0;reg[7:0]produced=0;
wire ready,tx_en,busy,line,rx_done;wire[7:0]tx_data,rx_data;
integer f;
music_packets dut(.clk(clk),.rst_n(rst_n),.rx_done(1'b0),.rx_data(8'd0),
 .frame_data(128'd0),.frame_valid(1'b0),.event_valid(event_valid),.event_data(event_data),
 .event_ready(ready),.note_map({16{8'd60}}),.map_version(8'd0),.mode(2'd2),
 .calibrated(1'b1),.selected_pad(4'd0),.dropped_events(16'd0),.map_changed(1'b0),
 .tx_busy(blocked||busy),.tx_en(tx_en),.tx_data(tx_data));
uart_tx #(.CLK_FREQ(1_000_000),.UART_BPS(100_000)) tx(clk,rst_n,tx_en,tx_data,line,busy);
uart_rx #(.CLK_FREQ(1_000_000),.UART_BPS(100_000)) rx(clk,rst_n,line,rx_done,rx_data);
always @(posedge clk)begin
 if(!rst_n)begin event_valid<=0;produced<=0;end
 else begin
  event_valid<=produce&&ready;
  if(produce&&ready)begin
   event_data<={produced,8'd80,8'd60,4'd0,produced[3:0]};produced<=produced+1'b1;
  end
 end
 if(rx_done)$fwrite(f,"%02x\n",rx_data);
end
initial begin
 f=$fopen("sim/captured_fifo.hex","w");
 repeat(3)@(negedge clk);rst_n=1;
 repeat(3)@(negedge clk);produce=1;
 repeat(45)@(negedge clk);produce=0;
 repeat(3)@(negedge clk);
 if(produced!=32 || dut.count!=32)$fatal(1,"reserved FIFO slot lost an in-flight event");
 blocked=0;
 repeat(50000)@(negedge clk);
 if(dut.count!=0)$fatal(1,"FIFO did not drain");
 $fclose(f);$display("PASS: full FIFO backpressure preserves all 32 registered-producer events");$finish;
end
endmodule
