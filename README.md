# MIDI16 · FPGA 触觉音乐打击垫

使用 Cyclone IV E FPGA 和 4×4 FSR 触觉阵列演奏。Windows 桌面端支持原声鼓、电子鼓、旋律与和弦预设，以及固定八拍的循环、叠录、单步撤回／重做和重置。

## 快速上手

1. 在 Windows 安装 Python 3.12。在仓库根目录运行 `host\install_windows.bat` 安装上位机依赖，然后运行 `host\start_pad.bat` 打开 Pad Studio。
2. 可以离线用鼠标或键盘 `1234 / QWER / ASDF / ZXCV` 试弹。
3. 使用硬件时，用 Quartus II 13.1 Programmer 经 USB-Blaster 下载 [workstation.sof](fpga/par/pad_output/workstation.sof)。工程目标为 `EP4CE10F17C8`，对应项目是 [workstation.qpf](fpga/par/workstation.qpf)。
4. 在桌面端选择板子的串口，点击「连接」。需要校准时先松开阵列，再点击「校准」。`KEY0–KEY3` 分别对应切预设、播放／暂停、录制、撤回／重做。

## 代码和资料

| 目录 | 内容 |
| --- | --- |
| [host](host) | 串口、桌面界面、音频和八拍循环。内置鼓组附有[采样许可证说明](host/pad_samples/LICENSES.md)。 |
| [fpga](fpga) | Verilog、引脚约束和 Quartus 工程，含板载四键版和[原型固件](fpga/par/output_files/main.sof)。 |
| [sim](sim) | Verilog 仿真与 Python 测试。 |
| [docs](docs) | 原型设计说明与测试记录。 |
| [scores](scores) | 原型示例乐谱和音频。 |

运行 Python 回归测试：

```powershell
.\host\.venv\Scripts\python.exe -B -m unittest discover -s sim
```

[原型操作手册](README_一步步操作.md) 和 [原型文件清单](MANIFEST.json) 随仓库保留，供对照旧工程。

## 团队协作

用 Issues 记录问题、复现步骤或任务，用 Discussions 讨论方案。修改建议可从独立分支发起 Pull Request。
