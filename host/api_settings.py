"""Independent music-app API configuration; never print a key."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_URL = 'https://api.siliconflow.cn/v1/chat/completions'

def is_video_model(model):
    return str(model).strip().rsplit('/',1)[-1].lower() == 'minimax-h3'

@dataclass
class APIConfig:
    api_url: str = DEFAULT_URL
    model: str = ''
    api_key: str = field(default='', repr=False)
    json_mode: bool = False
    timeout: int = 60

    def validate(self, require_model=True):
        u = urlsplit(self.api_url)
        if u.scheme != 'https' or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError('API_URL 必须是无账号、查询参数的 HTTPS 接口地址')
        if require_model and not self.model.strip():
            raise ValueError('请填写 MODEL_NAME：从 SiliconFlow 模型广场复制完整模型 ID')
        if require_model and is_video_model(self.model):
            raise ValueError('MiniMax-H3 是视频生成模型，不能用于音乐对话编曲。请点击“获取对话模型”，选择文本对话模型的完整ID。')
        if not self.api_key.strip() or self.api_key.startswith('Bearer ') or '*' in self.api_key:
            raise ValueError('请填写完整 API_KEY，不包含 Bearer 前缀或星号')
        if '\n' in self.api_key or '\r' in self.api_key:
            raise ValueError('API Key 中不能包含换行')
        return self

def load_config(path):
    path = Path(path)
    if path.is_dir():
        path = next((path/n for n in ['music_api_config.txt', 'api_config.txt', 'ai_config.json'] if (path/n).is_file()), path/'music_api_config.txt')
    data = {}
    if path.is_file():
        raw = path.read_bytes()
        if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
            text = raw.decode('utf-16')
        else:
            try: text = raw.decode('utf-8-sig')
            except UnicodeDecodeError: text = raw.decode('gb18030')
        if path.suffix.lower() == '.json':
            data = json.loads(text)
        else:
            seen = set()
            for number,line in enumerate(text.splitlines(),1):
                line = line.strip()
                if line and not line.startswith(('#', ';')) and '=' in line:
                    k, v = line.split('=', 1)
                    k = k.strip().upper()
                    if k in seen:raise ValueError(f'配置文件第{number}行出现重复字段')
                    seen.add(k)
                    v=v.strip()
                    if len(v)>=2 and v[0]==v[-1] and v[0] in '\"\'':v=v[1:-1].strip()
                    data[k] = v
                elif line and not line.startswith(('#',';')):
                    raise ValueError(f'配置文件第{number}行应为字段=内容')
    if not isinstance(data, dict):
        raise ValueError('API 配置应为 JSON 对象或字段=内容的文本')
    url = str(data.get('API_URL', data.get('api_url', DEFAULT_URL))).strip().rstrip('/')
    if url.endswith('/v1'):
        url += '/chat/completions'
    return APIConfig(url, str(data.get('MODEL_NAME', data.get('model', ''))).strip(),
                     str(data.get('API_KEY', data.get('api_key', ''))).strip() or
                     os.getenv('SILICONFLOW_API_KEY', '').strip(),
                     str(data.get('JSON_MODE', data.get('json_mode', 'false'))).lower() == 'true')

def save_config(path, config, remember_key=False):
    config.validate()
    values = {'API_KEY': config.api_key if remember_key else '', 'MODEL_NAME': config.model,
              'API_URL': config.api_url, 'JSON_MODE': str(config.json_mode).lower()}
    if any('\n' in v or '\r' in v for v in values.values()):
        raise ValueError('配置项不能包含换行')
    path = Path(path)
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text('\n'.join(k+'='+v for k, v in values.items())+'\n', encoding='utf-8')
    temporary.replace(path)

def safe_error(exc, key=''):
    text = str(exc)
    if key:
        text = text.replace(key, '[API Key 已隐藏]')
    return text[:900]
