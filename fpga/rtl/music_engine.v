// Process each synchronized sample on the 50 MHz clock.
module music_engine #(
 parameter integer CAL_FRAMES=32,
 parameter integer TRIGGER_DELTA=12,
 parameter integer RELEASE_DELTA=5
)(
 input clk, input rst_n,
 input sample_valid, input [3:0] sample_channel, input [7:0] sample_value,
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
reg calibration_started;
reg [15:0] cal_count;
reg [3:0] guide_pad;
reg guide_valid;
integer i;

// Inverse of the physical pad-to-multiplexer map.
function [3:0] pad_for_channel;
 input [3:0] channel;
 begin
  case(channel)
    0:pad_for_channel=0;   1:pad_for_channel=4;
    2:pad_for_channel=8;   3:pad_for_channel=12;
    4:pad_for_channel=1;   5:pad_for_channel=5;
    6:pad_for_channel=9;   7:pad_for_channel=13;
    8:pad_for_channel=14;  9:pad_for_channel=10;
   10:pad_for_channel=6;  11:pad_for_channel=2;
   12:pad_for_channel=15; 13:pad_for_channel=11;
   14:pad_for_channel=7;  15:pad_for_channel=3;
   default:pad_for_channel=0;
  endcase
 end
endfunction
wire [3:0] pad=pad_for_channel(sample_channel);
wire [7:0] idle_level=baseline[pad];
wire [8:0] delta=(sample_value>=idle_level) ? {1'b0,sample_value}-{1'b0,idle_level}
                                            : {1'b0,idle_level}-{1'b0,sample_value};
wire [7:0] velocity=delta>=9'd32 ? 8'd127 : {delta[5:0],2'b00};
wire mode_change=cycle_mode || (rx_done && (rx_data==8'hB2 || rx_data==8'hB3 || rx_data==8'hB4));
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
  mode<=PLAY; calibrated<=0; calibration_started<=0;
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
   // Restart from channel 0 so every pad contributes the same number of samples.
   calibrated<=0;cal_count<=0;calibration_started<=0;pressed<=0;
   map_changed<=1;dropped_events<=0;
   for(i=0;i<16;i=i+1)begin sums[i]<=0;baseline[i]<=0;end
  end else if(sample_valid)begin
   if(!calibrated)begin
    if(sample_channel==0)calibration_started<=1;
    if(calibration_started || sample_channel==0)begin
     sums[pad]<=sums[pad]+sample_value;
     if(cal_count==CAL_FRAMES-1)
      baseline[pad]<=(sums[pad]+sample_value)/CAL_FRAMES;
     if(sample_channel==15)begin
      cal_count<=cal_count+1'b1;
      if(cal_count==CAL_FRAMES-1)begin calibrated<=1;map_changed<=1;end
     end
    end
   end else if(!mode_change)begin
    // Absolute change supports either sensor polarity; hysteresis rearms on release.
    if(delta<=RELEASE_DELTA)pressed[pad]<=0;
    else if(delta>=TRIGGER_DELTA && !pressed[pad])begin
     pressed[pad]<=1;
     if(mode==CONFIG || mode==PLAY)selected_pad<=pad;
     if(mode==PLAY)begin
      if(event_ready)begin
       event_valid<=1;
       event_data<={map_version,velocity,notes[pad],4'd0,pad};
      end else if(dropped_events!=16'hffff)dropped_events<=dropped_events+1'b1;
     end
    end
   end
  end
 end
end
endmodule
