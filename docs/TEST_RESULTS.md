# 验证记录与边界

验证日期：2026-11-26。以下结果来自构建环境中的软件测试与RTL仿真，不是用户Windows或真实开发板测量。

| 检查 | 结果 | 覆盖内容 |
| --- | --- | --- |
| Icarus Verilog 12.0，Verilog 2005顶层编译 | 通过 | touch_music_top和工程RTL语法、实例接口 |
| tb_music | 通过 | 两帧加速校准、正负读数方向、按住不重发、16垫突发、配置模式不发声、改音、重新校准保留音符、反压计数、原始01/02/03行为 |
| tb_keys | 通过 | 单键释放、组合长按只触发一次、先后释放不产生误短按、短组合按下不误触发 |
| tb_fifo | 通过 | 阻塞UART使FIFO填满，保留寄存器化生产端在途事件；解除阻塞后32个事件全部发出 |
| 真实RTL UART上行回环 | 通过 | music_packets→原uart_tx串行位流→原uart_rx→十六进制捕获 |
| Python unittest | 11项全部通过 | 混合帧、逐字节碎片、坏校验恢复、错误长度、载荷含帧头、字段范围、UART捕获与FIFO顺序、乐谱、PCM、练习统计、模拟API输出 |
| Yosys通用综合与check | 通过，0个结构问题 | hierarchy、synth -noabc、check；不是Cyclone IV器件映射或时序签核 |
| pygame 2.6.1 / Python 3.12 虚拟SDL音频 | 通过 | 初始化49个音色、混音触发与停止；不证明实际扬声器发声 |
| WAV渲染与格式 | 通过 | 44.1kHz、16位单声道，四小节+尾音 |

`sim/captured_uart.hex` 是tb_music通过原UART TX/RX串行回环得到的518字节捕获，包含20条敲击事件和3条旧原始传感器帧，以及配置帧。`sim/captured_fifo.hex`验证32条排队事件全部保留。Python解析使用的正是这些捕获，不是只构造Python数据冒充RTL输出。

为缩短仿真，tb_music的校准参数改为2帧，UART参数采用1,000,000/100,000的时钟/波特率比例；正式顶层使用32帧、50MHz和115200。仿真向命令译码端口注入命令；上传字节则实际经过UART串行位级TX→RX回环。它不包含CH340、USB驱动或真实PC下行线路。

通用综合有预期提示：原I²C SDA三态逻辑的工具支持有限；动态索引数组被转换成寄存器。已修复初始检查中未使用包缓存字节的未驱动问题；最终check报告0问题。

## 尚未验证

- Windows上安装脚本与Tk窗口的实际交互、目标电脑声卡。
- Quartus II 13.1全编译、EP4CE10F17C8实际资源占用、引脚电气与时序收敛。
- 板载I²C和真实FSR读数、机械耦合、32帧校准效果、阈值适配。
- USB-Blaster下载、CH340串口与真实端到端延迟。
- 在线AI服务的真实请求（没有使用或消耗用户API Key）；已测试模拟API成功/非法结果的处理。

因此本包没有`.sof`、真机成功截图或声称已测得的发声延迟。应按照README逐项上板验收。

## 复现

Windows装有Icarus并加入PATH时可运行 `sim/run_sim.bat`。仅运行Python测试：在包根目录执行 `py -3 -m unittest discover -s sim -v`。如保留现有捕获文件，该部分会校验已有仿真捕获；重新运行RTL仿真才会生成新的捕获。

等价RTL命令（从包根目录执行）：

```text
iverilog -g2005 -Wall -s touch_music_top -o sim/top.vvp fpga/rtl/*.v
iverilog -g2012 -s tb_music -o sim/music.vvp fpga/rtl/*.v sim/tb_music.v
vvp sim/music.vvp
iverilog -g2012 -s tb_keys -o sim/keys.vvp fpga/rtl/music_keys.v sim/tb_keys.v
vvp sim/keys.vvp
iverilog -g2012 -s tb_fifo -o sim/fifo.vvp fpga/rtl/*.v sim/tb_fifo.v
vvp sim/fifo.vvp
```

