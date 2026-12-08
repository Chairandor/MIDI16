// Input levels have already passed through the original key_debounce module.
// Single-key actions occur on release; a chord consumes BOTH release actions.
module music_keys #(parameter integer HOLD_CYCLES=50_000_000)(
 input clk, input rst_n, input key0_n, input key1_n,
 output reg key0_short, output reg key1_short, output reg cycle_mode
);
reg prev0, prev1, chord, fired;
reg [31:0] hold_count;
always @(posedge clk or negedge rst_n) begin
 if (!rst_n) begin
  prev0<=1; prev1<=1; chord<=0; fired<=0; hold_count<=0;
  key0_short<=0; key1_short<=0; cycle_mode<=0;
 end else begin
  prev0<=key0_n; prev1<=key1_n;
  key0_short<=0; key1_short<=0; cycle_mode<=0;
  if (!key0_n && !key1_n) begin
   chord<=1;
   if (!fired) begin
    if (hold_count==HOLD_CYCLES-1) begin
     cycle_mode<=1; fired<=1;
    end else hold_count<=hold_count+1;
   end
  end else begin
   hold_count<=0;
   if (key0_n && key1_n && chord) begin chord<=0; fired<=0; end
   if (!chord) begin
    if (!prev0 && key0_n) key0_short<=1;
    if (!prev1 && key1_n) key1_short<=1;
   end
  end
 end
end
endmodule
