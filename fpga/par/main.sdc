# 50 MHz板载系统时钟 | 50 MHz onboard system clock.
create_clock -name sys_clk -period 20.000 [get_ports {clk}]

# i2c_dri内部dri_clk默认每62个系统时钟翻转一次， | The internal dri_clk in i2c_dri toggles every 62 system clock cycles by default;
# 因而完整周期为124个系统时钟周期。 | therefore, one full period spans 124 system clock cycles.
create_generated_clock \
    -name dri_clk \
    -source [get_ports {clk}] \
    -divide_by 124 \
    [get_registers {i2c_dri:u_i2c_dri|dri_clk}]

# 低速采集域与系统域之间通过sensor_frame_buffer中的同步接口通信。 | The slow acquisition domain communicates with the system domain through the synchronizers in sensor_frame_buffer.
# 按异步时钟域处理二者之间的普通数据路径，避免分析同相边沿。 | Treat ordinary paths between these domains as asynchronous to avoid analyzing coincident clock edges.
set_clock_groups \
    -asynchronous \
    -group [get_clocks {sys_clk}] \
    -group [get_clocks {dri_clk}]

derive_clock_uncertainty
