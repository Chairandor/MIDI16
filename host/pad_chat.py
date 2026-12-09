"""AI workspace for Pad Studio. Tk only receives results on its own thread."""
import json
import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, ttk

from ai_assistant import AssistantResult, SiliconFlowClient, execute_plan, make_context
from api_settings import APIConfig, load_config, safe_error, save_config
from music_core import DEFAULT_NOTES, note_name
from pad_loop import MAX_BARS
from pad_teaching import make_teaching
from pad_theme import ACCENT, BG, MUTED, PANEL, RED, TEXT, TILE, UI_FONT
from score_library import ScoreLibrary, midi_to_score
from score_model import imported_source, validate_score


ROOT = Path(__file__).resolve().parent.parent
MODES = ('自动判断', '原创编曲', '已有曲找谱', '演奏问答')


class PadChat(tk.Frame):
    def __init__(self, parent, desktop):
        super().__init__(parent, bg=BG)
        self.desktop = desktop
        self.library = ScoreLibrary(ROOT)
        self.history = []
        self.candidates = []
        self.score = None
        self.source = {}
        self.results = queue.Queue()
        self.worker = None
        self.generation = 0
        self.settings_window = None
        self.config_error = ''
        try:
            self.api_config = load_config(ROOT / 'host')
        except (OSError, ValueError):
            self.api_config = APIConfig()
            self.config_error = '配置无法读取'
        self._build()
        self._show_config()
        self.timer = self.after(50, self._poll)

    def _build(self):
        label, button = self.desktop.label, self.desktop.button
        theme = ttk.Style(self)
        for name in ('AI.TEntry', 'AI.TCombobox', 'AI.TSpinbox'):
            theme.configure(name, background=TILE, fieldbackground=TILE, foreground=TEXT,
                            insertcolor=TEXT, arrowcolor=TEXT, bordercolor=PANEL)
            theme.map(name, fieldbackground=[('readonly', TILE)], foreground=[('readonly', TEXT)])
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2, minsize=300)
        self.rowconfigure(0, weight=1)

        chat = tk.Frame(self, bg=PANEL, padx=14, pady=12)
        chat.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        head = tk.Frame(chat, bg=PANEL)
        head.pack(fill='x', pady=(0, 9))
        label(head, 'AI 助手', 16, TEXT, PANEL).pack(side='left')
        self.model_label = label(head, color=MUTED, bg=PANEL)
        self.model_label.pack(side='left', padx=9)
        button(head, 'API 设置', self.settings).pack(side='right')

        self.transcript = self._text(chat, height=5, state='disabled')
        self.transcript.master.pack(fill='both', expand=True)
        for role, color in [('user', '#99a8ff'), ('assistant', ACCENT), ('status', MUTED)]:
            self.transcript.tag_configure(role, foreground=color, font=(UI_FONT, 10, 'bold'))
        self._message('assistant', '可以聊演奏、生成旋律，或搜索已有曲谱。也可以直接输入曲名找谱。')

        options = tk.Frame(chat, bg=PANEL)
        options.pack(fill='x', pady=(9, 6))
        self.mode = tk.StringVar(value=MODES[0])
        ttk.Combobox(options, style='AI.TCombobox', textvariable=self.mode, values=MODES,
                     width=11, state='readonly').pack(side='left')
        button(options, '原创示例', lambda: self._fill('写一段轻快的四小节旋律，80 BPM。')).pack(side='left', padx=(6, 0))
        button(options, '清空对话', self.clear).pack(side='right')

        self.entry = tk.Text(chat, bg=TILE, fg=TEXT, insertbackground=TEXT, selectbackground='#385966',
                             relief='flat', height=3, wrap='word', font=(UI_FONT, 11), padx=9, pady=7,
                             highlightthickness=1, highlightbackground=TILE, highlightcolor=ACCENT)
        self.entry.pack(fill='x')
        self.entry.bind('<Control-Return>', self.send)
        row = tk.Frame(chat, bg=PANEL)
        row.pack(fill='x', pady=(7, 2))
        self.send_button = button(row, '发送  Ctrl+Enter', self.send, ACCENT, BG)
        self.send_button.pack(side='left')
        self.search_button = button(row, '按曲名找谱', self.search)
        self.search_button.pack(side='left', padx=6)
        self.cancel_button = button(row, '取消', self.cancel)
        self.cancel_button.pack(side='right')
        self.cancel_button.configure(state='disabled')
        self.status = label(chat, '就绪', 10, MUTED, PANEL)
        self.status.pack(fill='x', pady=(5, 0))

        scores = tk.Frame(self, bg=PANEL, padx=13, pady=12)
        scores.grid(row=0, column=1, sticky='nsew')
        score_head = tk.Frame(scores, bg=PANEL)
        score_head.pack(fill='x', pady=(0, 8))
        label(score_head, '曲谱', 16, TEXT, PANEL).pack(side='left')
        button(score_head, '导入 MIDI / JSON', self.import_score).pack(side='right')
        self.candidate_list = tk.Listbox(scores, height=4, width=25, bg=TILE, fg=TEXT,
                                         selectbackground='#385966', selectforeground=TEXT, exportselection=False,
                                         font=(UI_FONT, 10), bd=0, highlightthickness=0)
        self.candidate_list.pack(fill='x')
        self.candidate_list.bind('<Double-Button-1>', self.load_candidate)
        self.candidate_list.bind('<<ListboxSelect>>', self._select_candidate)

        search_row = tk.Frame(scores, bg=PANEL)
        search_row.pack(fill='x', pady=5)
        self.online = tk.BooleanVar(value=True)
        self._check(search_row, '联网找谱', self.online).pack(side='left')
        self.load_button = button(search_row, '载入所选', self.load_candidate)
        self.load_button.pack(side='right')
        self.load_button.configure(state='disabled')
        self.start_bar = tk.StringVar(value='1')
        self.bar_count = tk.StringVar(value='4')
        fields = tk.Frame(scores, bg=PANEL)
        fields.pack(fill='x', pady=(0, 8))
        for name, value, limit in [('起始小节', self.start_bar, 9999), ('节选小节', self.bar_count, MAX_BARS)]:
            label(fields, name, 9, MUTED, PANEL).pack(side='left', padx=(0, 3))
            ttk.Spinbox(fields, style='AI.TSpinbox', textvariable=value, from_=1, to=limit,
                        width=4).pack(side='left', padx=(0, 9))

        self.score_text = self._text(scores, height=4, state='disabled')
        self.score_text.master.pack(fill='both', expand=True)
        self._score_text('生成、载入或导入乐谱后，可在这里试听。')
        score_actions = tk.Frame(scores, bg=PANEL)
        score_actions.pack(fill='x', pady=(8, 0))
        self.preview_button = button(score_actions, '试听', self.preview)
        self.preview_button.pack(side='left')
        self.preview_button.configure(state='disabled')
        button(score_actions, '停止试听', self.stop_preview).pack(side='left', padx=4)
        self.source_button = button(score_actions, '来源', self.open_source)
        self.source_button.pack(side='right')
        self.source_button.configure(state='disabled')
        score_use = tk.Frame(scores, bg=PANEL)
        score_use.pack(fill='x', pady=(7, 0))
        self.insert_button = button(score_use, '加入当前草稿', self.add_score, ACCENT, BG)
        self.insert_button.pack(side='left', fill='x', expand=True, padx=(0, 4))
        self.insert_button.configure(state='disabled')
        self.teaching_button = button(score_use, '教学示例', self.start_teaching)
        self.teaching_button.pack(side='right')

    @staticmethod
    def _text(parent, height, state):
        wrap = tk.Frame(parent, bg=TILE)
        scrollbar = ttk.Scrollbar(wrap)
        field = tk.Text(wrap, height=height, width=24, state=state, wrap='word',
                        bg=TILE, fg=TEXT, selectbackground='#385966', font=(UI_FONT, 11),
                        relief='flat', bd=0, highlightthickness=0, padx=10, pady=8,
                        yscrollcommand=scrollbar.set)
        scrollbar.configure(command=field.yview)
        scrollbar.pack(side='right', fill='y')
        field.pack(side='left', fill='both', expand=True)
        return field

    @staticmethod
    def _check(parent, text, variable):
        return tk.Checkbutton(parent, text=text, variable=variable, bg=PANEL, fg=TEXT, selectcolor=TILE,
                              activebackground=PANEL, activeforeground=ACCENT, font=(UI_FONT, 10), bd=0)

    def _show_config(self):
        model = self.api_config.model.rsplit('/', 1)[-1]
        text = self.config_error or (model if self.api_config.api_key and model else 'SiliconFlow 未配置')
        self.model_label.configure(text=text[:24])

    def _message(self, role, text):
        self.transcript.configure(state='normal')
        name = {'user': '你', 'assistant': '音乐助手', 'status': '提示'}[role]
        self.transcript.insert('end', name + '\n', role)
        self.transcript.insert('end', text + '\n\n')
        if int(self.transcript.index('end-1c').split('.')[0]) > 1000:
            self.transcript.delete('1.0', '250.0')
        self.transcript.configure(state='disabled')
        self.transcript.see('end')

    def _score_text(self, text):
        self.score_text.configure(state='normal')
        self.score_text.delete('1.0', 'end')
        self.score_text.insert('1.0', text)
        self.score_text.configure(state='disabled')

    def _status(self, text, failed=False):
        self.status.configure(text=text, fg=RED if failed else MUTED)

    def _fill(self, text):
        self.entry.delete('1.0', 'end')
        self.entry.insert('1.0', text)
        self.entry.focus_set()

    def _search_options(self):
        start, count = int(self.start_bar.get()), int(self.bar_count.get())
        if not 1 <= start <= 9999 or not 1 <= count <= MAX_BARS:
            raise ValueError('请检查起始小节和节选长度')
        return {'online': self.online.get(), 'start_bar': start, 'bars': count}

    def _set_busy(self, busy):
        for control in (self.send_button, self.search_button):
            control.configure(state='disabled' if busy else 'normal')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.load_button.configure(state='normal' if self.candidates and not busy else 'disabled')

    def _submit(self, work, apply, on_error=None, secret=None):
        if self.worker is not None:
            self._status('上一请求尚未结束')
            return False
        self.generation += 1
        ticket = self.generation
        secret = self.api_config.api_key if secret is None else secret
        self._set_busy(True)
        self._status('处理中…')

        def run():
            try:
                value, error = work(), None
            except Exception as exc:
                value, error = None, safe_error(exc, secret)
            self.results.put((ticket, value, error, apply, on_error, secret))

        self.worker = threading.Thread(target=run, name='music-assistant', daemon=True)
        self.worker.start()
        return True

    def _poll(self):
        self.timer = self.after(50, self._poll)
        try:
            ticket, value, error, apply, on_error, secret = self.results.get_nowait()
        except queue.Empty:
            return
        self.worker = None
        self._set_busy(False)
        if ticket != self.generation:
            self._status('已取消')
            return
        self._status('就绪')
        try:
            if error is not None:
                if on_error:
                    on_error(error)
                else:
                    self._message('status', error)
            else:
                apply(value)
        except Exception as exc:
            self._message('status', safe_error(exc, secret))

    def cancel(self):
        if self.worker:
            self.generation += 1
            self.cancel_button.configure(state='disabled')
            self._status('已取消接收结果，等待请求结束')

    def clear(self):
        self.cancel()
        self.history.clear()
        self.transcript.configure(state='normal')
        self.transcript.delete('1.0', 'end')
        self.transcript.configure(state='disabled')

    def _accept(self, result):
        self._message('assistant', result.reply)
        if result.searched:
            self.candidates = result.candidates
            self.candidate_list.delete(0, 'end')
            for candidate in self.candidates:
                self.candidate_list.insert('end', f'{candidate.title}  ·  {candidate.composer}')
            if self.candidates:
                self.candidate_list.selection_set(0)
                self._select_candidate()
            else:
                self._show_score()
            self._set_busy(False)
        if result.score:
            self.score, self.source = result.score, result.provenance or {}
            self.candidate_list.selection_clear(0, 'end')
            self._show_score()

    def send(self, _event=None):
        text = self.entry.get('1.0', 'end').strip()
        if not text:
            return 'break'
        if len(text) > 1500:
            self._status('单次消息限 1500 字', failed=True)
            return 'break'
        try:
            client = SiliconFlowClient(self.api_config)
            options = self._search_options()
        except ValueError as exc:
            self._status('请检查 API 设置或节选参数', failed=True)
            self._message('status', safe_error(exc, self.api_config.api_key))
            return 'break'
        score, source = self.score, dict(self.source)
        candidates, history, mode = list(self.candidates), list(self.history), self.mode.get()
        context = make_context(DEFAULT_NOTES, score, candidates, source)

        def work():
            plan = client.ask(text, history, context, mode)
            result = execute_plan(plan, self.library, DEFAULT_NOTES, score, candidates, options, source)
            if client.last_warning:
                result.reply += '\n' + client.last_warning
            return result

        def done(result):
            self.history.extend(({'role': 'user', 'content': text}, {'role': 'assistant', 'content': result.reply}))
            self.history = self.history[-24:]
            self._accept(result)

        if self._submit(work, done):
            self._message('user', text)
            self.entry.delete('1.0', 'end')
        return 'break'

    def search(self):
        query = self.entry.get('1.0', 'end').strip()
        if not query or len(query) > 160:
            self._status('请输入曲名，最多 160 字', failed=True)
            return
        online = self.online.get()
        plan = {'action': 'search', 'reply': '', 'query': query}
        if self._submit(lambda: execute_plan(plan, self.library, DEFAULT_NOTES, None,
                                            options={'online': online}), self._accept):
            self._message('user', '找谱 · ' + query)
            self.entry.delete('1.0', 'end')

    def _selected(self):
        selection = self.candidate_list.curselection()
        return self.candidates[selection[0]] if selection else None

    def _source_url(self):
        candidate = self._selected()
        return candidate.source_url if candidate else self.source.get('source_url', '')

    def _select_candidate(self, _event=None):
        candidate = self._selected()
        if candidate:
            text = '\n'.join(str(s) for s in (candidate.title, candidate.composer,
                                             candidate.provider, candidate.instrument, candidate.source_url) if s)
            self._score_text(text)
        else:
            self._show_score()
        self.source_button.configure(state='normal' if self._source_url().startswith('https://') else 'disabled')

    def _show_score(self):
        if self.score:
            score = self.score
            parts = [score['title'], f"{score['bars']} 小节  ·  {score['bpm']} BPM  ·  {len(score['events'])} 个音符"]
            parts.extend(self.source[key] for key in ('kind', 'license', 'attribution', 'adaptation') if self.source.get(key))
            sequence = '  '.join(note_name(event['note']) for event in score['events'])
            self._score_text('\n'.join(parts) + '\n\n' + sequence)
        else:
            self._score_text('生成、载入或导入乐谱后，可在这里试听。')
        self.teaching_button.configure(text='应用到演奏台' if self.score else '教学示例')
        for button in (self.preview_button, self.insert_button):
            button.configure(state='normal' if self.score else 'disabled')
        self.source_button.configure(state='normal' if self._source_url().startswith('https://') else 'disabled')

    def load_candidate(self, _event=None):
        candidate = self._selected()
        if candidate is None:
            self._status('请先选择一个候选', failed=True)
            return
        try:
            options = self._search_options()
        except ValueError:
            self._status('请检查起始小节和节选长度', failed=True)
            return

        def work():
            score, source = self.library.load(candidate, DEFAULT_NOTES, options['start_bar'], options['bars'])
            return AssistantResult('已载入曲谱，可以先试听。', score, source)

        self._submit(work, self._accept)

    def open_source(self):
        url = self._source_url()
        if url.startswith('https://'):
            webbrowser.open(url)

    def import_score(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[('曲谱', '*.mid *.midi *.json')])
        if not path:
            return
        try:
            options = self._search_options()
        except ValueError:
            self._status('请检查起始小节和节选长度', failed=True)
            return
        path = Path(path)

        def work():
            if path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError('曲谱文件不能超过 4 MB')
            if path.suffix.lower() == '.json':
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                score, source = validate_score(data, DEFAULT_NOTES), imported_source(data)
            else:
                score, changes = midi_to_score(path.read_bytes(), DEFAULT_NOTES, path.stem,
                                               options['start_bar'], options['bars'])
                source = {'kind': '本地 MIDI', 'adaptation': changes}
            return AssistantResult('已导入曲谱，可以先试听。', score, source)

        self._submit(work, self._accept)

    def preview(self):
        if self.score:
            self.desktop.performance.play_preview(self.score)
            self._status(f"试听 · {self.score['bpm']} BPM")

    def stop_preview(self):
        self.desktop.performance.stop_preview()
        self._status('试听已停止')

    def start_teaching(self):
        try:
            score = self.score
            if score is None:
                score, _ = self.library.load(self.library.local()[0], DEFAULT_NOTES)
            self.desktop.start_teaching(make_teaching(score))
        except (OSError, ValueError) as exc:
            self._status(str(exc), failed=True)

    def add_score(self):
        if not self.score:
            return
        try:
            self.desktop.performance.append_score(self.score)
        except ValueError as exc:
            self._status(str(exc), failed=True)
            return
        self._status('已加入当前草稿，回放使用演奏台 BPM')
        self.desktop.show_view('studio')

    def settings(self):
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        win = self.settings_window = tk.Toplevel(self, bg=BG)
        win.title('Pad Studio · SiliconFlow')
        win.transient(self.winfo_toplevel())
        box = tk.Frame(win, bg=PANEL, padx=16, pady=14)
        box.pack(fill='both', expand=True, padx=10, pady=10)
        label, button = self.desktop.label, self.desktop.button
        fields = {name: tk.StringVar(win, getattr(self.api_config, name)) for name in ('api_url', 'model', 'api_key')}
        label(box, 'API 地址', 10, MUTED, PANEL).pack(anchor='w')
        ttk.Entry(box, style='AI.TEntry', textvariable=fields['api_url'], width=53).pack(fill='x', pady=(2, 8))
        label(box, '对话模型 ID', 10, MUTED, PANEL).pack(anchor='w')
        models = ttk.Combobox(box, style='AI.TCombobox', textvariable=fields['model'])
        models.pack(fill='x', pady=(2, 8))
        label(box, 'API Key', 10, MUTED, PANEL).pack(anchor='w')
        ttk.Entry(box, style='AI.TEntry', textvariable=fields['api_key'], show='•').pack(fill='x', pady=(2, 8))
        remember = tk.BooleanVar(win, False)
        json_mode = tk.BooleanVar(win, self.api_config.json_mode)
        self._check(box, '记住 API Key（明文保存在本机）', remember).pack(anchor='w')
        self._check(box, '启用 JSON 模式', json_mode).pack(anchor='w')
        status = label(box, '', 10, MUTED, PANEL)
        status.configure(wraplength=410)
        status.pack(fill='x', pady=(7, 7))

        def set_status(text):
            if win.winfo_exists():
                status.configure(text=text)

        def config(require_model=True):
            return APIConfig(**{name: value.get().strip() for name, value in fields.items()},
                             json_mode=json_mode.get()).validate(require_model=require_model)

        def apply():
            try:
                validated = config()
                save_config(ROOT / 'host' / 'music_api_config.txt', validated, remember.get())
            except (OSError, ValueError) as exc:
                set_status(safe_error(exc, fields['api_key'].get()))
                return
            self.api_config, self.config_error = validated, ''
            self._show_config()
            win.destroy()

        def request(list_models=False):
            try:
                client = SiliconFlowClient(config(require_model=not list_models))
            except ValueError as exc:
                set_status(safe_error(exc, fields['api_key'].get()))
                return

            def show_models(values):
                if win.winfo_exists():
                    models.configure(values=values)
                    if not fields['model'].get() and values:
                        fields['model'].set(values[0])
                    set_status(f'已获取 {len(values)} 个对话模型')

            worker = client.list_chat_models if list_models else client.test_connection
            result = show_models if list_models else lambda _: set_status('连接成功')
            if self._submit(worker, result, set_status, secret=client.config.api_key):
                set_status('处理中…')
            else:
                set_status('请等待当前请求结束')

        actions = tk.Frame(box, bg=PANEL)
        actions.pack(fill='x')
        button(actions, '获取模型', lambda: request(True)).pack(side='left')
        button(actions, '测试连接', request).pack(side='left', padx=5)
        button(actions, '应用', apply, ACCENT, BG).pack(side='right')

    def close(self):
        self.generation += 1
        self.after_cancel(self.timer)
