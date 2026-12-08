# 独立大模型对话作曲 API

从用户提供的 `fpga_music_lab.zip` 中提取 API 配置、请求客户端、乐谱校验与本地试听功能。Python 3.9+，仅标准库，无需 FPGA、串口、pygame 或 GUI。

## 配置与运行

进入本目录，把 `music_api_config.example.txt` 复制为 `music_api_config.txt`，填写完整 `MODEL_NAME` 和 `API_KEY`（不含 Bearer）。模型 ID 从自己账号的模型列表选择。也可将密钥放入环境变量 `SILICONFLOW_API_KEY`，保持配置中的 API_KEY 为空。

```sh
python chat.py --models
python chat.py --test
python chat.py --prompt "创作四小节轻快的原创旋律" --wav
python chat.py --wav
```

多轮模式可继续输入“慢一点”“把第二小节改得更活泼”，输入 `/quit` 退出。历史仅保留在当前进程，不自动上传本地其他文件；请求会发送当前乐谱及最近对话。每次成功生成/修改会覆盖输出 JSON 和可选 WAV，可用 `--output outputs/song1` 指定路径前缀。

## 功能边界

- 使用 SiliconFlow/OpenAI 兼容的 chat completions 接口进行对话；返回原创乐谱 JSON，不是音频生成服务。
- 支持原创、修改、速度调整和一般问答；保留多轮上下文。
- 校验音符范围、4/4拍、1–16小节、1–64事件、40–160 BPM、四分之一拍网格及单音不重叠。
- WAV 是原项目的本地合成试听，采用固定约0.45秒的音色包络，并非完整音符时值渲染；乐谱 JSON 保存原始时值。
- 未包含原项目的原曲检索、教学、FPGA工程或硬件通信。此目录不输出 MIDI 文件。
- 请求失败或乐谱无效时保留原有乐谱。支持超时、响应大小限制、密钥脱敏及禁止API重定向。

## 代码复用

在本目录或将本目录加入 Python 模块搜索路径后：

```python
from api_settings import load_config
from client import SiliconFlowClient
from chat import MusicSession
session = MusicSession(SiliconFlowClient(load_config('music_api_config.txt')))
result = session.ask('创作四小节舒缓的原创旋律')
print(result['reply'])
print(session.score)
```

`client.py` 源自 `host/ai_assistant.py`，缩小到 compose/tempo/reply；`api_settings.py` 源自同名配置模块；`score.py` 仅抽取 `host/music_core.py` 的相关函数；`chat.py` 为独立入口。

## 验证

```sh
python -m unittest discover -s tests -v
```

测试使用模拟响应，不消耗 API 额度。真实联网调用需使用者配置自己的密钥和模型；本次提取未执行付费模型请求。不要提交真实配置文件。
