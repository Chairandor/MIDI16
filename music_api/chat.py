"""Standalone CLI and reusable multi-turn music session (Python 3.9+)."""
import argparse
import json
from pathlib import Path
from api_settings import load_config
from client import SiliconFlowClient
from score import DEFAULT_NOTES, validate_score, render_score

class MusicSession:
    def __init__(self, client, notes=None):
        self.client = client
        self.notes = list(DEFAULT_NOTES if notes is None else notes)
        self.score = None
        self.history = []

    def ask(self, request):
        if not isinstance(request, str) or not request.strip():
            raise ValueError('请输入音乐创作要求')
        plan = self.client.ask(request, self.history,
            {'available_midi_notes': self.notes, 'current_score': self.score})
        action = plan.get('action')
        new_score = self.score
        if action == 'compose':
            new_score = validate_score(plan.get('score'), self.notes)
        elif action == 'tempo':
            if self.score is None:
                raise ValueError('请先生成旋律，再修改速度')
            bpm = plan.get('bpm')
            if type(bpm) is not int or not 40 <= bpm <= 160:
                raise ValueError('BPM 必须是40到160的整数')
            new_score = validate_score(dict(self.score, bpm=bpm), self.notes)
        elif action != 'reply':
            raise ValueError('不支持的动作')
        if not isinstance(plan.get('reply'), str):
            raise ValueError('响应缺少reply')
        self.score = new_score
        self.history.extend([{'role':'user','content':request},
                             {'role':'assistant','content':json.dumps(plan,ensure_ascii=False)}])
        self.history = self.history[-12:]
        return plan

def main():
    parser = argparse.ArgumentParser(description='通过大模型对话生成原创旋律')
    parser.add_argument('--config', default=str(Path(__file__).with_name('music_api_config.txt')))
    parser.add_argument('--prompt', help='单次请求；省略时进入多轮对话')
    parser.add_argument('--output', default='generated_music', help='JSON/WAV输出路径前缀')
    parser.add_argument('--wav', action='store_true', help='使用本地合成器导出试听WAV')
    parser.add_argument('--test', action='store_true', help='发送一次连接测试请求')
    parser.add_argument('--models', action='store_true', help='获取可用对话模型')
    args = parser.parse_args()
    try:
        client = SiliconFlowClient(load_config(args.config))
        if args.models:
            print('\n'.join(client.list_chat_models())); return
        if args.test:
            print(client.test_connection()); return
        session = MusicSession(client)
        while True:
            try:
                request = args.prompt if args.prompt is not None else input('你（/quit退出）: ')
            except EOFError:
                break
            if request.strip() == '/quit': break
            try:
                result = session.ask(request)
                print('AI:', result['reply'])
                if session.score is not None and result['action'] in ('compose','tempo'):
                    target = Path(args.output + '.json')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(json.dumps(session.score,ensure_ascii=False,indent=2),encoding='utf-8')
                    print('乐谱已保存:', target)
                    if args.wav:
                        render_score(session.score, args.output + '.wav')
                        print('试听已保存:', args.output + '.wav')
            except ValueError as exc:
                if args.prompt is not None: raise
                print('请求失败:', exc)
            if args.prompt is not None: break
    except (ValueError, OSError) as exc:
        parser.exit(1, f'错误: {exc}\n')

if __name__ == '__main__':
    main()
