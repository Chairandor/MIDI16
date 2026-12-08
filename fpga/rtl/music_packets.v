// One packet owner for UART TX: never interleave bytes from different frames.
// Preserves the old 01/02/03 raw-data protocol; adds single-byte music commands.
module music_packets #(parameter HAS_CONTROL_KEYS=0)(
 input clk,input rst_n,input rx_done,input [7:0] rx_data,
 input [127:0] frame_data,input frame_valid,
 input event_valid,input [31:0] event_data,output event_ready,
 input [127:0] note_map,input [7:0] map_version,input [1:0] mode,
 input calibrated,input [3:0] selected_pad,input [15:0] dropped_events,
 input map_changed,input tx_busy,output reg tx_en,output reg [7:0] tx_data,
 input [3:0] control_keys,output reg controls_enabled
);
reg [31:0] fifo[0:31];
reg [4:0] wr_ptr,rd_ptr;
reg [5:0] count;
reg stream_enable,once_pending,raw_pending,map_pending;
reg [127:0] raw_snapshot;
reg [7:0] sequence_number;
reg [7:0] packet[0:31];
reg [5:0] length,index;
reg [2:0] state;
reg [7:0] checksum;
integer j;
reg [3:0] keys_pending;
reg capability_pending;
wire control_command=HAS_CONTROL_KEYS && rx_done && (rx_data==8'hB6 || rx_data==8'hB7);
wire [1:0] key_id=keys_pending[0] ? 2'd0 : keys_pending[1] ? 2'd1 :
                  keys_pending[2] ? 2'd2 : 2'd3;
wire report_control=(state==0 && count==0 && controls_enabled && !control_command);
wire report_capability=report_control && capability_pending;
wire report_key=report_control && !capability_pending && (keys_pending!=0);
wire [7:0] control_kind=report_capability ? 8'h93 : 8'h92;
wire [7:0] control_payload=report_capability ? 8'd1 : {6'd0,key_id};
wire [3:0] sent_key=report_key ? (4'b0001 << key_id) : 4'b0;

always @(posedge clk or negedge rst_n)begin
 if(!rst_n)begin
  controls_enabled<=0;capability_pending<=0;keys_pending<=0;
 end else if(control_command)begin
  controls_enabled<=rx_data==8'hB6;capability_pending<=rx_data==8'hB6;keys_pending<=0;
 end else if(controls_enabled)begin
  keys_pending<=(keys_pending & ~sent_key) | control_keys;
  if(report_capability)capability_pending<=0;
 end
end
wire pop=(state==0 && count!=0);
// The registered producer may have one event already in flight after READY
// falls. Accept it into the reserved 32nd slot; READY only gates NEW production.
wire push=event_valid && (count<32);
assign event_ready=(count<31); // reserve one slot for the registered producer
wire raw_cmd=rx_done && (rx_data==1 || rx_data==2 || rx_data==3);
always @(posedge clk or negedge rst_n)begin
 if(!rst_n)begin wr_ptr<=0;rd_ptr<=0;count<=0;end
 else begin
  if(push)begin fifo[wr_ptr]<=event_data;wr_ptr<=wr_ptr+1'b1;end
  if(pop)rd_ptr<=rd_ptr+1'b1;
  case({push,pop})
   2'b10:count<=count+1'b1;
   2'b01:count<=count-1'b1;
   default:count<=count;
  endcase
 end
end
always @(posedge clk or negedge rst_n)begin
 if(!rst_n)begin
  stream_enable<=0;once_pending<=0;raw_pending<=0;map_pending<=1;
  raw_snapshot<=0;sequence_number<=0;state<=0;index<=0;length<=0;
  tx_en<=0;tx_data<=0;
  for(j=0;j<32;j=j+1)packet[j]<=0;
 end else begin
  tx_en<=0;
  // Frame capture cannot coincide with a mode-changing raw command.
  if(frame_valid && !raw_pending && (stream_enable||once_pending) && !raw_cmd)begin
   raw_snapshot<=frame_data;raw_pending<=1;once_pending<=0;
  end
  if(raw_cmd)case(rx_data)
   1:begin stream_enable<=0;once_pending<=1;end
   2:begin stream_enable<=1;once_pending<=0;end
   3:begin stream_enable<=0;once_pending<=0;end
  endcase
  case(state)
   0:begin
    index<=0;
    if(count!=0)begin
     packet[0]<=8'hA5;packet[1]<=8'h5A;packet[2]<=8'h90;packet[3]<=4;
     packet[4]<=sequence_number;
     packet[5]<=fifo[rd_ptr][7:0];packet[6]<=fifo[rd_ptr][15:8];
     packet[7]<=fifo[rd_ptr][23:16];packet[8]<=fifo[rd_ptr][31:24];
     packet[9]<=8'h90 ^ 8'h04 ^ sequence_number ^ fifo[rd_ptr][7:0] ^
       fifo[rd_ptr][15:8] ^ fifo[rd_ptr][23:16] ^ fifo[rd_ptr][31:24];
     length<=10;state<=1;sequence_number<=sequence_number+1'b1;
    end else if(report_capability || report_key)begin
     packet[0]<=8'hA5;packet[1]<=8'h5A;packet[2]<=control_kind;packet[3]<=1;
     packet[4]<=sequence_number;packet[5]<=control_payload;
     packet[6]<=control_kind ^ 8'd1 ^ sequence_number ^ control_payload;
     length<=7;state<=1;sequence_number<=sequence_number+1'b1;
    end else if(map_pending)begin
     packet[0]<=8'hA5;packet[1]<=8'h5A;packet[2]<=8'h91;packet[3]<=22;
     packet[4]<=sequence_number;
     packet[5]<={6'd0,mode};packet[6]<=map_version;
     packet[7]<={7'd0,calibrated};packet[8]<={4'd0,selected_pad};
     packet[9]<=dropped_events[15:8];packet[10]<=dropped_events[7:0];
     checksum=8'h91 ^ 8'd22 ^ sequence_number ^ {6'd0,mode} ^ map_version ^
      {7'd0,calibrated} ^ {4'd0,selected_pad} ^ dropped_events[15:8] ^ dropped_events[7:0];
     for(j=0;j<16;j=j+1)begin
      packet[11+j]<=note_map[j*8+:8];checksum=checksum ^ note_map[j*8+:8];
     end
     packet[27]<=checksum;length<=28;state<=1;map_pending<=0;
     sequence_number<=sequence_number+1'b1;
    end else if(raw_pending)begin
     packet[0]<=8'hAA;packet[1]<=8'h55;packet[2]<=8'h80;packet[3]<=16;
     packet[4]<=sequence_number;
     checksum=8'h80 ^ 8'h10 ^ sequence_number;
     for(j=0;j<16;j=j+1)begin
      packet[5+j]<=raw_snapshot[j*8+:8];checksum=checksum ^ raw_snapshot[j*8+:8];
     end
     packet[21]<=checksum;length<=22;state<=1;raw_pending<=0;
     sequence_number<=sequence_number+1'b1;
    end
   end
   1:if(!tx_busy)begin tx_data<=packet[index];tx_en<=1;state<=2;end
   2:state<=3;
   3:if(tx_busy)state<=4;
   4:if(!tx_busy)begin
    if(index==length-1)state<=0;
    else begin index<=index+1'b1;state<=1;end
   end
   default:state<=0;
  endcase
  // Last assignment wins: a concurrent new mapping must not be lost.
  if(map_changed || (rx_done && (rx_data==8'hB0 || rx_data==8'hB5)))map_pending<=1;
 end
end
endmodule
