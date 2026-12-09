module touch_music_top(
    input               clk,
    input               rst_n,

    input               key0,
    input               key1,
`ifdef MIDI16_WORKSTATION
    input               key2,
    input               key3,
`endif

    input               uart_rxd,
    output              uart_txd,

    output      [5:0]   seg_sel,
    output      [7:0]   seg_led,

    output      [3:0]   mux,
    output              i2c_scl,
    inout               sda
);

localparam integer CLK_FREQ = 50_000_000;
localparam integer UART_BPS = 115_200;

wire         dri_clk;
wire         i2c_exec;
wire         i2c_read;
wire [15:0]  i2c_addr;
wire [7:0]   i2c_data_w;
wire [7:0]   i2c_data_r;
wire         i2c_done;

wire [7:0]   sample_data;
wire         sample_valid;

wire         key0_filter;
wire         key1_filter;
wire [3:0]   display_channel;
wire [7:0]   display_data;
wire [127:0] frame_data;
wire         frame_valid;
wire         channel_valid;
wire [3:0]   channel_index;
wire [7:0]   channel_value;

wire [19:0]  display_number;
wire         display_en;
wire         display_sign;
wire [5:0]   display_point;

wire         uart_rx_done;
wire [7:0]   uart_rx_data;
wire         uart_tx_busy;
wire         uart_tx_en;
wire [7:0]   uart_tx_data;

wire key0_short,key1_short,cycle_mode;
wire legacy_key0,legacy_key1,legacy_cycle;
wire [3:0] workstation_keys;
wire workstation_enabled;
assign key0_short=legacy_key0 && !workstation_enabled;
assign key1_short=legacy_key1 && !workstation_enabled;
assign cycle_mode=legacy_cycle && !workstation_enabled;

`ifdef MIDI16_WORKSTATION
localparam WORKSTATION=1;
wire key2_filter,key3_filter;
wire [3:0] filtered_keys={key3_filter,key2_filter,key1_filter,key0_filter};
reg [3:0] previous_keys;
always @(posedge clk or negedge rst_n)
    if(!rst_n) previous_keys<=4'hf;
    else previous_keys<=filtered_keys;
assign workstation_keys=previous_keys & ~filtered_keys;
key_debounce u_more_keys (
    .clk(clk),.rst_n(rst_n),.key0(key2),.key1(key3),
    .key0_filter(key2_filter),.key1_filter(key3_filter)
);
wire legacy_key0_n=key3_filter; // Original QSF used M16 for logical key0.
`else
localparam WORKSTATION=0;
assign workstation_keys=4'b0;
wire legacy_key0_n=key0_filter;
`endif
wire [1:0] music_mode;
wire calibrated,event_valid,event_ready,map_changed;
wire [31:0] event_data;
wire [127:0] note_map;
wire [7:0] map_version;
wire [3:0] selected_pad;
wire [15:0] dropped_events;
wire [19:0] music_display;

// I2C驱动仍保留原有低速dri_clk结构 | The I2C driver retains its original slow dri_clk architecture.
i2c_dri #(
    .SLAVE_ADDR (7'b1001000),
    .CLK_FREQ   (CLK_FREQ),
    .I2C_FREQ   (100_000)
) u_i2c_dri (
    .clk        (clk),
    .rst_n      (rst_n),
    .i2c_exec   (i2c_exec),
    .bit_ctrl   (1'b0),
    .i2c_rh_wl  (i2c_read),
    .i2c_addr   (i2c_addr),
    .i2c_data_w (i2c_data_w),
    .i2c_data_r (i2c_data_r),
    .i2c_done   (i2c_done),
    .scl        (i2c_scl),
    .sda        (sda),
    .dri_clk    (dri_clk)
);

// PCF8591采集控制，工作在dri_clk时钟域 | PCF8591 acquisition control runs in the dri_clk domain.
at8591_acq #(
    .CONTROL_BYTE (8'h02)
) u_sensor_acq (
    .clk        (dri_clk),
    .rst_n      (rst_n),
    .i2c_read    (i2c_read),
    .i2c_exec   (i2c_exec),
    .i2c_addr   (i2c_addr),
    .i2c_data_w (i2c_data_w),
    .i2c_data_r (i2c_data_r),
    .i2c_done   (i2c_done),
    .sample_data  (sample_data),
    .mux_channel  (mux),
    .sample_valid (sample_valid)
);

// 按键、缓存、显示和UART统一使用50 MHz系统时钟 | Buttons, buffering, display, and UART all use the 50 MHz system clock.
key_debounce #(
    .CNT_MAX (20'd1_000_000)
) u_key_debounce (
    .clk         (clk),
    .rst_n       (rst_n),
    .key0        (key0),
    .key1        (key1),
    .key0_filter (key0_filter),
    .key1_filter (key1_filter)
);

sensor_frame_buffer u_sensor_frame_buffer (
    .clk          (clk),
    .rst_n        (rst_n),
    .mux_channel    (mux),
    .sample_data    (sample_data),
    .sample_valid   (sample_valid),
    .key0_filter  (~(key0_short && music_mode==0)),
    .key1_filter  (~(key1_short && music_mode==0)),
    .display_channel (display_channel),
    .display_data    (display_data),
    .frame_data      (frame_data),
    .frame_valid     (frame_valid),
    .channel_valid   (channel_valid),
    .channel_index   (channel_index),
    .channel_value   (channel_value)
);

adc_display_formatter #(
    .V_REF_MV (20'd3300)
) u_adc_display_formatter (
    .channel_index  (display_channel),
    .adc_data       (display_data),
    .display_value  (display_number),
    .display_enable (display_en),
    .display_sign   (display_sign),
    .display_points (display_point)
);

seg_led u_seg_led (
    .clk     (clk),
    .rst_n   (rst_n),
    .data    (music_mode==0 ? display_number : music_display),
    .point   (music_mode==0 ? display_point : 6'b000000),
    .en      (display_en),
    .sign    (display_sign),
    .seg_sel (seg_sel),
    .seg_led (seg_led)
);

uart_core #(
    .CLK_FREQ (CLK_FREQ),
    .UART_BPS (UART_BPS)
) u_uart_core (
    .clk          (clk),
    .rst_n        (rst_n),
    .uart_tx_data (uart_tx_data),
    .uart_tx_en   (uart_tx_en),
    .uart_txd     (uart_txd),
    .uart_tx_busy (uart_tx_busy),
    .uart_rxd     (uart_rxd),
    .uart_rx_done (uart_rx_done),
    .uart_rx_data (uart_rx_data)
);

music_keys u_music_keys (
 .clk(clk),.rst_n(rst_n),.key0_n(legacy_key0_n || workstation_enabled),.key1_n(key1_filter || workstation_enabled),
 .key0_short(legacy_key0),.key1_short(legacy_key1),.cycle_mode(legacy_cycle)
);
music_engine u_music_engine (
 .clk(clk),.rst_n(rst_n),.sample_valid(channel_valid),
 .sample_channel(channel_index),.sample_value(channel_value),
 .key0_short(key0_short),.key1_short(key1_short),.cycle_mode(cycle_mode),
 .rx_done(uart_rx_done),.rx_data(uart_rx_data),.event_ready(event_ready),
 .event_valid(event_valid),.event_data(event_data),.mode(music_mode),
 .calibrated(calibrated),.note_map(note_map),.map_version(map_version),
 .map_changed(map_changed),.selected_pad(selected_pad),
 .dropped_events(dropped_events),.display_value(music_display)
);
music_packets #(.HAS_CONTROL_KEYS(WORKSTATION)) u_music_packets (
 .clk(clk),.rst_n(rst_n),.rx_done(uart_rx_done),.rx_data(uart_rx_data),
 .control_keys(workstation_keys),.controls_enabled(workstation_enabled),
 .frame_data(frame_data),.frame_valid(frame_valid),.event_valid(event_valid),
 .event_data(event_data),.event_ready(event_ready),.note_map(note_map),
 .map_version(map_version),.mode(music_mode),.calibrated(calibrated),
 .selected_pad(selected_pad),.dropped_events(dropped_events),.map_changed(map_changed),
 .tx_busy(uart_tx_busy),.tx_en(uart_tx_en),.tx_data(uart_tx_data)
);
endmodule
