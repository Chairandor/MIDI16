// All music logic is in the original 50 MHz domain. Raw frame is snapshotted
// before sequentially visiting pads; physical pad order follows the lab map.
module music_engine #(
 parameter integer CAL_FRAMES=32,
 parameter integer TRIGGER_DELTA=12,
 parameter integer RELEASE_DELTA=5
)(
 input clk, input rst_n, input [127:0] frame_data, input frame_valid,
 input key0_short, input key1_short, input cycle_mode,
 input rx_done, input [7:0] rx_data, input event_ready,
 output reg event_valid, output reg [31:0] event_data,
 output reg [1:0] mode, output reg calibrated,
 output [127:0] note_map, output reg [7:0] map_version,
 output reg map_changed, output reg [3:0] selected_pad,
 output reg [15:0] dropped_events, output [19:0] display_value
);
localparam MONITOR=0, CONFIG=1, PLAY=2;
reg [7:0] notes[0:15];
reg [7:0] baseline[0:15];
reg [15:0] sums[0:15];
reg [15:0] pressed;
reg [127:0] scan_data;
reg scanning;
reg [3:0] scan_pad;
reg [15:0] cal_count;
reg [3:0] guide_pad;
reg guide_valid;
integer i;
reg [7:0] raw_value;
reg [8:0] delta;
reg [7:0] velocity;
function [3:0] channel_for_pad;
 input [3:0] p;
 begin
  case(p)
   0:channel_for_pad=0; 1:channel_for_pad=4;
   2:channel_for_pad=11;3:channel_for_pad=15;
   4:channel_for_pad=1;5:channel_for_pad=5;
   6:channel_for_pad=10;7:channel_for_pad=14;
   8:channel_for_pad=2;9:channel_for_pad=6;
   10:channel_for_pad=9;11:channel_for_pad=13;
   12:channel_for_pad=3;13:channel_for_pad=7;
   14:channel_for_pad=8;15:channel_for_pad=12;
  endcase
 end
endfunction
function [7:0] default_note;
 input integer p;
 begin
  case(p)
   0:default_note=60;1:default_note=62;2:default_note=64;3:default_note=65;
   4:default_note=67;5:default_note=69;6:default_note=71;7:default_note=72;
   8:default_note=74;9:default_note=76;10:default_note=77;11:default_note=79;
   12:default_note=81;13:default_note=83;14:default_note=84;15:default_note=86;
  endcase
 end
endfunction
genvar g;
generate for(g=0;g<16;g=g+1) begin: map_pack
 assign note_map[g*8+:8]=notes[g];
end endgenerate
wire [3:0] shown_pad=(mode==PLAY && guide_valid)?guide_pad:selected_pad;
assign display_value=(!calibrated) ? 20'd900000+cal_count :
 mode*20'd100000+shown_pad*20'd1000+notes[shown_pad];
always @(posedge clk or negedge rst_n) begin
 if(!rst_n) begin
  mode<=PLAY; calibrated<=0; scanning<=0; scan_pad<=0; scan_data<=0;
  cal_count<=0; pressed<=0; map_version<=0; map_changed<=1;
  selected_pad<=0; dropped_events<=0; event_valid<=0; event_data<=0;
  guide_valid<=0; guide_pad<=0;
  for(i=0;i<16;i=i+1) begin notes[i]<=default_note(i); baseline[i]<=0; sums[i]<=0; end
 end else begin
  event_valid<=0; map_changed<=0;
  if(cycle_mode) begin
   if(mode==PLAY) mode<=MONITOR; else mode<=mode+1'b1;
   pressed<=16'hffff; guide_valid<=0; map_changed<=1;
  end
  if(rx_done) begin
   case(rx_data)
    8'hB2:begin mode<=PLAY;pressed<=16'hffff;guide_valid<=0;map_changed<=1;end
    8'hB3:begin mode<=CONFIG;pressed<=16'hffff;guide_valid<=0;map_changed<=1;end
    8'hB4:begin mode<=MONITOR;pressed<=16'hffff;guide_valid<=0;map_changed<=1;end
    8'hDF:guide_valid<=0;
    default:if(rx_data[7:4]==4'hC)begin guide_valid<=1;guide_pad<=rx_data[3:0];end
   endcase
  end
  if(mode==CONFIG && calibrated) begin
   if(key0_short && !key1_short && notes[selected_pad]>48) begin
    notes[selected_pad]<=notes[selected_pad]-1'b1;
    map_version<=map_version+1'b1;map_changed<=1;
   end else if(key1_short && !key0_short && notes[selected_pad]<96) begin
    notes[selected_pad]<=notes[selected_pad]+1'b1;
    map_version<=map_version+1'b1;map_changed<=1;
   end
  end
  if(rx_done && rx_data==8'hB1) begin
   // Recalibration retains configured notes; hands must be off the array.
   calibrated<=0;cal_count<=0;scanning<=0;pressed<=0;
   map_changed<=1;dropped_events<=0;
   for(i=0;i<16;i=i+1)begin sums[i]<=0;baseline[i]<=0;end
  end else begin
   if(frame_valid && !scanning)begin scan_data<=frame_data;scan_pad<=0;scanning<=1;end
   if(scanning)begin
    raw_value=scan_data[channel_for_pad(scan_pad)*8+:8];
    if(!calibrated)begin
     sums[scan_pad]<=sums[scan_pad]+raw_value;
     if(cal_count==CAL_FRAMES-1)
      baseline[scan_pad]<=(sums[scan_pad]+raw_value)/CAL_FRAMES;
    end else begin
     // Absolute deviation supports either polarity. Initial zero-load
     // calibration and release hysteresis are essential; not a force sensor.
     if(raw_value>=baseline[scan_pad]) delta=raw_value-baseline[scan_pad];
     else delta=baseline[scan_pad]-raw_value;
     if(delta<=RELEASE_DELTA) pressed[scan_pad]<=0;
     else if(delta>=TRIGGER_DELTA && !pressed[scan_pad])begin
      pressed[scan_pad]<=1;
      if(mode==CONFIG)selected_pad<=scan_pad;
      if(mode==PLAY)begin
       selected_pad<=scan_pad;
       if(delta>=32)velocity=127;else velocity=delta*4;
       if(event_ready)begin
        event_valid<=1;
        event_data<={map_version,velocity,notes[scan_pad],4'd0,scan_pad};
       end else if(dropped_events!=16'hffff)dropped_events<=dropped_events+1'b1;
      end
     end
    end
    if(scan_pad==15)begin
     scanning<=0;
     if(!calibrated)begin
      cal_count<=cal_count+1'b1;
      if(cal_count==CAL_FRAMES-1)begin calibrated<=1;map_changed<=1;end
     end
    end else scan_pad<=scan_pad+1'b1;
   end
  end
 end
end
endmodule
