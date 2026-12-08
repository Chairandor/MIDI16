module adc_display_formatter #(
    parameter [19:0] V_REF_MV = 20'd3300
)(
    input       [3:0]   channel_index,
    input       [7:0]   adc_data,

    output      [19:0]  display_value,
    output              display_enable,
    output              display_sign,
    output      [5:0]   display_points
);

wire [19:0] voltage_mv;
wire [19:0] channel_prefix;

// 使用毫伏单位：voltage_mv约等于V_REF_MV*adc_data/256。 | Use millivolts: voltage_mv is approximately V_REF_MV*adc_data/256.
assign voltage_mv = (V_REF_MV * adc_data) >> 8;
assign channel_prefix = channel_index * 20'd10_000;

assign display_value  = voltage_mv + channel_prefix;
assign display_points = 6'b011000;
assign display_enable = 1'b1;
assign display_sign   = 1'b0;

endmodule
