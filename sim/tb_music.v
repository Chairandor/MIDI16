`timescale 1ns/1ps
module tb_music;
reg clk=0;always #5 clk=~clk;
reg rst_n=0,k0=0,k1=0,cycle=0,rx_done=0,allow_events=1;
reg[7:0]rx_data=0,raw_data=0;
reg[3:0]raw_channel=0;
reg raw_valid=0;
wire[127:0]frame_data;
wire frame_valid,channel_valid;
wire[3:0]channel_index;
wire[7:0]channel_value;
wire ready,fifo_ready,event_valid,map_changed,calibrated;
wire[31:0]event_data;wire[1:0]mode;wire[127:0]notes;wire[7:0]version;
wire[3:0]selected;wire[15:0]dropped;wire[19:0]display_value;
wire tx_en,busy,serial_line,receive_done;wire[7:0]tx_data,receive_data;
integer file,received=0,hits=0,i,raw_before;
assign ready=fifo_ready&&allow_events;
sensor_frame_buffer sensor(
 .clk(clk),.rst_n(rst_n),.mux_channel(raw_channel),.sample_data(raw_data),.sample_valid(raw_valid),
 .key0_filter(1'b1),.key1_filter(1'b1),.display_channel(),.display_data(),
 .frame_data(frame_data),.frame_valid(frame_valid),.channel_valid(channel_valid),
 .channel_index(channel_index),.channel_value(channel_value));
music_engine #(.CAL_FRAMES(2)) engine(
 .clk(clk),.rst_n(rst_n),.sample_valid(channel_valid),
 .sample_channel(channel_index),.sample_value(channel_value),
 .key0_short(k0),.key1_short(k1),.cycle_mode(cycle),.rx_done(rx_done),.rx_data(rx_data),
 .event_ready(ready),.event_valid(event_valid),.event_data(event_data),.mode(mode),
 .calibrated(calibrated),.note_map(notes),.map_version(version),.map_changed(map_changed),
 .selected_pad(selected),.dropped_events(dropped),.display_value(display_value));
music_packets packets(
 .clk(clk),.rst_n(rst_n),.rx_done(rx_done),.rx_data(rx_data),.frame_data(frame_data),
 .frame_valid(frame_valid),.event_valid(event_valid),.event_data(event_data),.event_ready(fifo_ready),
 .note_map(notes),.map_version(version),.mode(mode),.calibrated(calibrated),
 .selected_pad(selected),.dropped_events(dropped),.map_changed(map_changed),
 .tx_busy(busy),.tx_en(tx_en),.tx_data(tx_data));
uart_tx #(.CLK_FREQ(1_000_000),.UART_BPS(100_000)) tx(
 .clk(clk),.rst_n(rst_n),.uart_tx_en(tx_en),.uart_tx_data(tx_data),
 .uart_txd(serial_line),.uart_tx_busy(busy));
uart_rx #(.CLK_FREQ(1_000_000),.UART_BPS(100_000)) rx(
 .clk(clk),.rst_n(rst_n),.uart_rxd(serial_line),.uart_rx_done(receive_done),.uart_rx_data(receive_data));
always @(posedge clk)begin
 if(receive_done)begin $fwrite(file,"%02x\n",receive_data);received=received+1;end
 if(event_valid)hits=hits+1;
end
task wait_cycles;input integer n;begin repeat(n)@(negedge clk);end endtask
task command;input[7:0]value;begin
 @(negedge clk);rx_data=value;rx_done=1;@(negedge clk);rx_done=0;
end endtask
task sample;input[3:0]channel;input[7:0]value;begin
 @(negedge clk);raw_channel=channel;raw_data=value;raw_valid=1;
 @(negedge clk);raw_valid=0;wait_cycles(4);
end endtask
task frame;input[127:0]value;integer ch;begin
 for(ch=0;ch<16;ch=ch+1)sample(ch[3:0],value[ch*8+:8]);
end endtask
reg[127:0]v;
initial begin
 file=$fopen("sim/captured_uart.hex","w");
 wait_cycles(4);rst_n=1;wait_cycles(2);
 frame({16{8'd100}});frame({16{8'd100}});
 if(!calibrated)$fatal(1,"calibration not ready");
 command(1);frame({16{8'd100}});wait_cycles(10000);
 sample(0,130);
 if(hits!=1 || frame_valid)$fatal(1,"CH0 did not trigger within five clocks before the frame");
 v={16{8'd100}};v[7:0]=130;frame(v);frame(v);wait_cycles(3000);
 if(hits!=1)$fatal(1,"held pad retriggered");
 frame({16{8'd100}});v[7:0]=80;frame(v);wait_cycles(3000);
 if(hits!=2)$fatal(1,"negative polarity not detected");
 frame({16{8'd100}});frame({16{8'd130}});wait_cycles(30000);
 if(hits!=18)$fatal(1,"16-pad burst missing events");
 command(8'hB3);frame({16{8'd100}});
 v={16{8'd100}};v[4*8+:8]=130;frame(v);
 if(selected!=1)$fatal(1,"physical pad mapping wrong");
 @(negedge clk);k1=1;@(negedge clk);k1=0;wait_cycles(3);
 if(notes[1*8+:8]!=63 || version!=1)$fatal(1,"note assignment failed");
 if(hits!=18)$fatal(1,"config mode emitted a sound");
 command(8'hFF);wait_cycles(3);if(mode!=1)$fatal(1,"invalid command changed mode");
 command(8'hB0);wait_cycles(10000);
 command(8'hB2);frame({16{8'd100}});frame(v);wait_cycles(3000);
 if(hits!=19)$fatal(1,"new note event missing");
 allow_events=0;frame({16{8'd100}});v={16{8'd100}};v[15*8+:8]=140;frame(v);
 if(dropped!=1)$fatal(1,"backpressure not counted");
 allow_events=1;command(8'hB0);wait_cycles(10000);
 command(8'hB1);sample(15,200);
 frame({16{8'd110}});
 if(calibrated)$fatal(1,"partial frame counted for recalibration");
 frame({16{8'd110}});
 if(!calibrated || notes[1*8+:8]!=63)$fatal(1,"recalibration destroyed mapping");
 v={16{8'd110}};v[11*8+:8]=80;frame(v);wait_cycles(3000);
 if(hits!=20)$fatal(1,"post-calibration event missing");
 command(2);frame({16{8'd110}});wait_cycles(6000);
 frame({16{8'd110}});wait_cycles(6000);command(3);wait_cycles(10000);
 raw_before=received;frame({16{8'd110}});wait_cycles(6000);
 if(received!=raw_before)$fatal(1,"03 did not stop raw streaming");
 command(8'hB4);frame({16{8'd110}});frame({16{8'd150}});wait_cycles(10000);
 if(hits!=20)$fatal(1,"monitor mode emitted music");
 $fclose(file);$display("PASS: per-channel early trigger, calibration, polarity, hold suppression, burst, mapping, config, commands, backpressure, loopback UART; hits=%0d bytes=%0d",hits,received);
 $finish;
end
initial begin #20000000;$fatal(1,"simulation timeout");end
endmodule
