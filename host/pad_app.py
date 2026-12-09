"""MIDI16 desktop pad. Serial input and loop audio run independently of Tk."""
import queue
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from music_app import SerialLink
from pad_audio import PRESETS, Pad, PadMixer
from pad_presets import ImportedSample
from pad_arrange import draft_hits
from pad_loop import BEATS_PER_BAR, MAX_BARS
from pad_editor import ProjectEditor
from pad_session import Performance
from pad_teaching import PAD_COLORS, PAD_GLOWS
from pad_theme import BG, PANEL, TILE, TEXT, MUTED, ACCENT, RED, UI_FONT, MONO
from pad_chat import PadChat


KEYS = '1234qwerasdfzxcv'


class Desktop:
    def __init__(self, root, performance):
        self.root = root
        self.performance = performance
        self.link = None
        self.serial_events = queue.Queue()
        self.keys_down = set()
        self.hello = False
        self.controls = False
        self.calibrated = False
        self.calibrating = False
        self.connection_deadline = 0
        self.query_at = 0
        self.display_preset = None
        self.buttons = []
        self.pads = []
        self.preset_buttons = []
        self.pad_menu = None
        self.custom_choices = ()
        self.teaching = None
        self.teaching_index = 0
        self.hovered_pad = None

        root.title('MIDI16 · Pad Studio')
        root.geometry('1040x725')
        root.minsize(880, 640)
        root.configure(bg=BG)
        ttk.Style(root).theme_use('clam')
        self._build()
        self.refresh_ports()
        root.bind('<KeyPress>', self.key_press)
        root.bind('<KeyRelease>', lambda event: self.keys_down.discard(event.keysym.lower()))
        root.bind('<FocusOut>', lambda event: self.keys_down.clear() if event.widget == root else None)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.timer = root.after(25, self.poll)

    @staticmethod
    def label(parent, text='', size=11, color=TEXT, bg=BG, family=UI_FONT):
        return tk.Label(parent, text=text, font=(family, size), fg=color, bg=bg,
                        anchor='w', takefocus=False)

    @staticmethod
    def button(parent, text, command, bg=TILE, fg=TEXT, width=0):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground='#334355', activeforeground=TEXT,
                         disabledforeground='#758092', font=(UI_FONT, 10), relief='flat',
                         bd=0, padx=11, pady=7, width=width, cursor='hand2',
                         highlightthickness=1, highlightbackground=bg, highlightcolor=ACCENT)

    def _build(self):
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill='x', padx=22, pady=(15, 8))
        self.label(header, 'MIDI16', 24, ACCENT, family=MONO).pack(side='left')
        self.label(header, 'Pad Studio', 17).pack(side='left', padx=(13, 0))
        self.view_buttons = {}
        for key, text in (('assistant', 'AI 助手'), ('project', '作品编辑'), ('studio', '演奏台')):
            button = self.button(header, text, lambda view=key: self.show_view(view))
            button.pack(side='right', padx=(5, 0))
            self.view_buttons[key] = button

        device = tk.Frame(self.root, bg=PANEL)
        device.pack(fill='x', padx=22)
        self.label(device, 'FPGA', 11, ACCENT, PANEL, MONO).pack(side='left', padx=10)
        self.port = ttk.Combobox(device, state='readonly', width=18)
        self.port.pack(side='left', padx=(0, 6), pady=7)
        self.button(device, '刷新', self.refresh_ports).pack(side='left', padx=(0, 4))
        self.connect_button = self.button(device, '连接', self.connect)
        self.connect_button.pack(side='left', padx=(0, 4))
        self.calibrate_button = self.button(device, '校准', self.calibrate)
        self.calibrate_button.pack(side='left', padx=(0, 4))
        self.clear_draft = self.button(device, '清空草稿', self.performance.reset_loop)
        self.clear_draft.pack(side='left', padx=(0, 8))
        self.device_text = self.label(device, '离线', color=MUTED, bg=PANEL)
        self.device_text.pack(side='left')

        self.studio_page = tk.Frame(self.root, bg=BG)
        self.ai_page = PadChat(self.root, self)
        self.editor_page = ProjectEditor(self.root, self)
        main = tk.Frame(self.studio_page, bg=BG)
        main.pack(expand=True, fill='both', padx=22, pady=12)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, minsize=278)
        main.rowconfigure(0, weight=1)

        grid = tk.Frame(main, bg=BG)
        grid.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        for i in range(4):
            grid.rowconfigure(i, weight=1, uniform='pad')
            grid.columnconfigure(i, weight=1, uniform='pad')
        for index, key in enumerate(KEYS):
            pad = tk.Frame(grid, bg=TILE, cursor='hand2',
                           highlightthickness=1, highlightbackground='#3b4858')
            pad.grid(row=index // 4, column=index % 4, sticky='nsew', padx=3, pady=3)
            hint = self.label(pad, key.upper(), 12, MUTED, TILE, MONO)
            hint.pack(anchor='nw', padx=10, pady=(7, 0))
            label = self.label(pad, size=15, bg=TILE)
            label.pack(anchor='w', padx=10, expand=True)
            meter = tk.Canvas(pad, height=3, bg='#394552', bd=0, highlightthickness=0)
            meter.pack(fill='x', padx=10, pady=(0, 8))
            for widget in (pad, hint, label, meter):
                widget.bind('<ButtonPress-1>', lambda event, i=index: self.performance.strike(i, 106))
                widget.bind('<Button-3>', lambda event, i=index: self.open_pad_menu(event, i))
                widget.bind('<Enter>', lambda _event, i=index: self._hover_pad(i))
                widget.bind('<Leave>', lambda _event: self._hover_pad(None))
            self.pads.append((pad, hint, label, meter))

        side = tk.Frame(main, bg=PANEL, padx=13, pady=10)
        side.grid(row=0, column=1, sticky='nsew')
        self.preset_title = self.label(side, '演奏预设', 12, TEXT, PANEL)
        self.preset_title.pack(fill='x', pady=(0, 5))
        for i, preset in enumerate(PRESETS):
            button = self.button(side, f'{preset.name}  ·  {preset.detail}',
                                 lambda index=i: self.performance.select(index))
            button.configure(pady=4)
            button.pack(fill='x', pady=2)
            self.preset_buttons.append(button)

        custom_row = tk.Frame(side, bg=PANEL)
        custom_row.pack(fill='x', pady=(4, 0))
        self.custom_box = ttk.Combobox(custom_row, state='disabled', width=13)
        self.custom_box.pack(side='left', expand=True, fill='x')
        self.custom_box.bind('<<ComboboxSelected>>', self.select_custom)
        self.button(custom_row, '新建预设', self.create_preset).pack(side='right', padx=(6, 0))

        self.controls_title = self.label(side, '板载按键 / 电脑快捷键', 11, MUTED, PANEL)
        self.controls_title.pack(fill='x', pady=(13, 5))
        for i, action in enumerate(('切换预设', '播放', '录制', '循环本轮')):
            button = self.button(side, f'KEY{i}  /  F{i+1}     {action}',
                                 lambda key=i: self.performance.control(key))
            button.configure(pady=4)
            button.pack(fill='x', pady=2)
            self.buttons.append(button)

        self.strength = self.label(side, '力度  —', 10, MUTED, PANEL, MONO)
        self.strength.pack(fill='x', pady=(7, 0))
        if self.performance.bank.error or self.performance.unavailable_sounds:
            issue = self.performance.bank.error or '部分自定义音频缺失或无法读取'
            self.label(side, issue, 9, RED, PANEL).pack(fill='x')

        self.teaching_box = tk.Frame(side, bg=TILE, padx=8, pady=5)
        self.teaching_text = self.label(self.teaching_box, size=10, bg=TILE)
        self.teaching_text.configure(wraplength=230, justify='left')
        self.teaching_text.pack(fill='x', pady=(0, 4))
        navigation = tk.Frame(self.teaching_box, bg=TILE)
        navigation.pack(fill='x')
        self.previous_step = self.button(navigation, '上一步', lambda: self._turn_step(-1), PANEL)
        self.previous_step.pack(side='left', fill='x', expand=True, padx=(0, 3))
        self.next_step = self.button(navigation, '下一步', lambda: self._turn_step(1), PANEL)
        self.next_step.pack(side='left', fill='x', expand=True, padx=(3, 0))
        for button in (self.previous_step, self.next_step):
            button.configure(pady=2)

        self.compact_controls = False
        self.root.bind('<Configure>', self._fit_controls, add='+')
        transport = tk.Frame(self.studio_page, bg=PANEL, padx=12, pady=7)
        transport.pack(side='bottom', fill='x', padx=22, pady=(0, 15), before=main)
        top = tk.Frame(transport, bg=PANEL)
        top.pack(fill='x')
        self.transport_text = self.label(top, '第 1 段', size=12, bg=PANEL)
        self.transport_text.pack(side='left', padx=(0, 14))
        options = tk.Frame(top, bg=PANEL)
        options.pack(side='left')
        actions = tk.Frame(top, bg=PANEL)
        actions.pack(side='right')
        self.tick_option = tk.BooleanVar(value=True)
        self.performance.set_metronome(True)
        tk.Checkbutton(options, text='节拍器', variable=self.tick_option, bg=PANEL, fg=TEXT,
                       activebackground=PANEL, activeforeground=ACCENT, selectcolor=TILE,
                       command=lambda: self.performance.set_metronome(self.tick_option.get()),
                       font=(UI_FONT, 10), bd=0).pack(side='right', padx=(10, 0))
        self.label(options, 'BPM', 10, MUTED, PANEL, MONO).pack(side='right', padx=(0, 5))
        self.bpm = ttk.Spinbox(options, from_=40, to=200, width=5, command=self.apply_bpm)
        self.display_bpm = self.performance.snapshot().bpm
        self.bpm.set(self.display_bpm)
        self.bpm.pack(side='right')
        self.bpm.bind('<Return>', self.apply_bpm)
        self.bpm.bind('<FocusOut>', self.apply_bpm)
        self.section_field = ttk.Spinbox(options, from_=1, to=9999, width=6, command=self.apply_section)
        self.section_field.set(self.performance.snapshot().section + 1)
        self.section_field.pack(side='right', padx=(0, 10))
        self.section_field.bind('<Return>', self.apply_section)
        self.section_field.bind('<FocusOut>', self.apply_section)
        self.display_section = None
        self.display_segment_bars = None
        self.label(options, '全曲选段', 10, MUTED, PANEL).pack(side='right', padx=(0, 5))
        self.length_box = ttk.Combobox(options, values=tuple(f'{n} 小节' for n in range(1, MAX_BARS + 1)),
                                      state='readonly', width=9)
        self.length_box.set('选择段长')
        self.length_box.pack(side='right', padx=(0, 10))
        self.length_box.bind('<<ComboboxSelected>>', self.apply_section)
        self.label(options, '段长', 10, MUTED, PANEL).pack(side='right', padx=(0, 5))
        self.import_button = self.button(actions, '导入到作品', self.import_draft, ACCENT, BG)
        self.import_button.pack(side='right')
        self.draft_redo = self.button(actions, '重做', lambda: self.performance.edit_draft_history(True))
        self.draft_redo.pack(side='right', padx=4)
        self.draft_undo = self.button(actions, '撤回', self.performance.edit_draft_history)
        self.draft_undo.pack(side='right')
        self.timeline = tk.Canvas(transport, height=40, bg=PANEL, bd=0, highlightthickness=0)
        self.timeline.pack(fill='x', pady=(4, 0))
        self.show_view('studio')

    def _fit_controls(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        height = self.root.winfo_height() if event is None else event.height
        compact = height < 700 or self.teaching is not None
        if compact == self.compact_controls:
            return
        self.compact_controls = compact
        for button in (*self.preset_buttons, *self.buttons):
            button.configure(pady=1 if compact else 4)

    def _hover_pad(self, index):
        self.hovered_pad = index

    def start_teaching(self, teaching):
        self.performance.apply_teaching_step(teaching.steps[0])
        self.teaching, self.teaching_index = teaching, 0
        self.preset_title.pack_forget()
        self.controls_title.pack_forget()
        self.teaching_box.pack(fill='x', pady=(4, 0))
        self.timeline.configure(height=66)
        self._fit_controls()
        self._update_teaching_text()
        self.show_view('studio')

    def stop_teaching(self):
        if self.teaching is None:
            return
        self.teaching = None
        self.teaching_box.pack_forget()
        self.preset_title.pack(fill='x', pady=(0, 5), before=self.preset_buttons[0])
        self.controls_title.pack(fill='x', pady=(13, 5), before=self.buttons[0])
        self.timeline.configure(height=40)
        self._fit_controls()

    def _turn_step(self, direction):
        if self.teaching is None or self.performance.snapshot().recording:
            return
        index = self.teaching_index + direction
        if index == len(self.teaching.steps):
            self.stop_teaching()
            return
        if index < 0:
            return
        try:
            self.performance.apply_teaching_step(self.teaching.steps[index])
        except ValueError:
            return
        self.teaching_index = index
        self._update_teaching_text()

    def _update_teaching_text(self):
        step = self.teaching.steps[self.teaching_index]
        count = len(self.teaching.steps)
        self.teaching_text.configure(text=f'{self.teaching_index + 1}/{count}  {step.description}')
        self.next_step.configure(text='结束教学' if self.teaching_index == count - 1 else '下一步')

    def _teaching_cues(self, state):
        if self.teaching is None or state.bars is None:
            return ()
        step = self.teaching.steps[self.teaching_index]
        if state.preset != step.preset:
            return ()
        first = state.section * state.bars * BEATS_PER_BAR
        return tuple(cue for cue in step.cues if first <= cue.beat < first + state.bars * BEATS_PER_BAR)

    def create_preset(self):
        self._save_pad_mapping(self.performance.snapshot().preset, duplicate=True)

    def select_custom(self, _event=None):
        index = self.custom_box.current()
        if index >= 0:
            self.performance.select(len(PRESETS) + index)

    @staticmethod
    def _menu(parent):
        return tk.Menu(parent, tearoff=False, bg=PANEL, fg=TEXT, activebackground=ACCENT,
                       activeforeground=BG, disabledforeground=MUTED, font=(UI_FONT, 10))

    def open_pad_menu(self, event, pad_index):
        if self.pad_menu is not None:
            self.pad_menu.destroy()
        menu = self.pad_menu = self._menu(self.root)
        base_index = self.performance.snapshot().preset
        current = self.performance.presets[base_index].pads[pad_index]
        menu.add_command(label=f'Pad {pad_index + 1} · {current.label}', state='disabled')
        menu.add_separator()
        for preset in PRESETS:
            choices = self._menu(menu)
            for pad in preset.pads:
                choices.add_command(label=pad.label,
                                    command=lambda item=pad: self._save_pad_mapping(base_index, pad_index, item))
            menu.add_cascade(label=preset.name + ' · ' + preset.detail, menu=choices)
        if self.performance.bank.samples:
            library = self._menu(menu)
            for voice, label in sorted(self.performance.bank.samples.items(), key=lambda item: item[1].casefold()):
                pad = Pad(label, (voice,))
                library.add_command(label=label, state='disabled' if voice in self.performance.unavailable_sounds else 'normal',
                                    command=lambda item=pad: self._save_pad_mapping(base_index, pad_index, item))
            menu.add_cascade(label='我的音频', menu=library)
        menu.add_separator()
        menu.add_command(label='导入音频…', command=lambda: self.import_pad_audio(base_index, pad_index))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return 'break'

    def import_pad_audio(self, base_index, pad_index):
        filename = filedialog.askopenfilename(parent=self.root, title='为 Pad 选择音频',
            filetypes=[('音频文件', '*.wav *.ogg *.mp3 *.flac'), ('所有文件', '*.*')])
        if not filename:
            return
        source = Path(filename)
        try:
            sound = self.performance.audio.decode_sample(source)
            sample = ImportedSample(source.stem, sound.get_raw())
        except ValueError as exc:
            messagebox.showerror('导入音频', str(exc), parent=self.root)
            return
        pad = Pad(self.performance.bank.samples.get(sample.voice, sample.label), (sample.voice,))
        self._save_pad_mapping(base_index, pad_index, pad, sample=sample, sound=sound)

    def _save_pad_mapping(self, base_index, pad_index=None, pad=None, sample=None, sound=None, duplicate=False):
        name = None
        if duplicate or base_index < len(PRESETS):
            base = self.performance.presets[base_index].name
            existing = {preset.name.casefold() for preset in self.performance.presets}
            default = f'{base} 自定义'
            number = 2
            while default.casefold() in existing:
                default = f'{base} 自定义 {number}'
                number += 1
            title = '新建自定义预设' if duplicate else '将音色另存到自定义预设'
            name = simpledialog.askstring(title, '预设名称', initialvalue=default, parent=self.root)
            if name is None:
                return
            name = name.strip()
        try:
            self.performance.save_preset(base_index, name, pad_index, pad, sample, sound)
        except (OSError, ValueError) as exc:
            messagebox.showerror('无法保存预设', str(exc), parent=self.root)

    def import_draft(self):
        state = self.performance.snapshot()
        if state.recording or not state.unplaced.takes:
            return
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title('导入到作品')
        win.transient(self.root)
        win.grab_set()
        start = tk.StringVar(win, str(min(take.start for take in state.unplaced.takes) + 1))
        repeats = tk.StringVar(win, '1')
        fields = (('起始小节', start), ('循环次数', repeats))
        for row, (label, value) in enumerate(fields):
            self.label(win, label, color=TEXT, bg=PANEL).grid(row=row, column=0, sticky='w', padx=12, pady=6)
            field = ttk.Spinbox(win, from_=1, to=999999, textvariable=value, width=16)
            field.grid(row=row, column=1, sticky='ew', padx=(0, 12), pady=6)
            if row == 1 and not any(take.repeat for take in state.unplaced.takes):
                field.configure(state='disabled')
        status = self.label(win, size=10, color=RED, bg=PANEL)

        def apply():
            try:
                try:
                    first, count = int(start.get()), int(repeats.get())
                except ValueError:
                    raise ValueError('起始小节和循环次数须为正整数') from None
                index = self.performance.add_track(first - 1, count)
            except ValueError as exc:
                status.configure(text=str(exc))
                status.grid(row=len(fields), column=0, columnspan=2, sticky='ew', padx=12, pady=4)
                return
            win.destroy()
            self.show_view('project')
            self.editor_page.reveal_import(index)

        self.button(win, '导入', apply, ACCENT, BG).grid(row=len(fields) + 1, column=1,
                                                      sticky='e', padx=12, pady=9)
        win.bind('<Return>', lambda _event: apply())

    def show_view(self, name):
        self.keys_down.clear()
        self.hovered_pad = None
        self.performance.change_view(name)
        self.studio_page.pack_forget()
        self.ai_page.pack_forget()
        self.editor_page.pack_forget()
        self.active_view = name
        self.editor_page.active = name == 'project'
        self.clear_draft.configure(state='normal' if name == 'studio' else 'disabled')
        if name == 'studio':
            self.studio_page.pack(fill='both', expand=True)
            self.root.focus_set()
        elif name == 'project':
            self.editor_page.pack(fill='both', expand=True, padx=22, pady=(10, 12))
            self.editor_page.poll()
            self.editor_page.timeline.focus_set()
        else:
            self.ai_page.pack(fill='both', expand=True, padx=22, pady=(12, 15))
            self.ai_page.entry.focus_set()
        for key, button in self.view_buttons.items():
            button.configure(bg=ACCENT if key == name else TILE, fg=BG if key == name else TEXT)

    def key_press(self, event):
        key = event.keysym.lower()
        if self.active_view == 'project':
            if key == 'f2' and key not in self.keys_down:
                self.keys_down.add(key)
                self.editor_page.play()
                return 'break'
            if event.state & 0x4 and key in ('z', 'y'):
                self.editor_page.history(key == 'y' or bool(event.state & 1))
                return 'break'
            return
        if self.active_view != 'studio':
            return
        if key == 'escape' and self.teaching is not None:
            self.stop_teaching()
            return 'break'
        if event.state & 0x4 and key in ('z', 'y'):
            self.performance.edit_draft_history(key == 'y' or bool(event.state & 1))
            return 'break'
        if key in ('f1', 'f2', 'f3', 'f4'):
            if key not in self.keys_down:
                self.performance.control(int(key[1]) - 1)
            self.keys_down.add(key)
            return 'break'
        if key in KEYS and len(key) == 1 and event.widget not in (
                self.bpm, self.port, self.section_field, self.length_box, self.custom_box):
            if key not in self.keys_down:
                self.performance.strike(KEYS.index(key), 98)
            self.keys_down.add(key)
            return 'break'

    def refresh_ports(self):
        from serial.tools.list_ports import comports
        ports = sorted(comports(), key=lambda port: port.device)
        self.port['values'] = [port.device for port in ports]
        if not self.link and self.port.get() not in self.port['values']:
            matching = [port.device for port in ports if 'CH340' in port.description.upper()]
            self.port.set(matching[0] if matching else ports[0].device if ports else '')

    def connect(self):
        if self.link:
            self.disconnect()
            return
        if not self.port.get():
            self.device_text.configure(text='未找到串口')
            return
        try:
            self.hello = self.controls = self.calibrated = self.calibrating = False
            self.link = SerialLink(self.port.get(), self.serial_events, None, on_packet=self.on_packet)
            for cmd in (3, 0xB2, 0xB6, 0xB0):
                self.link.send(cmd)
            self.connection_deadline = time.perf_counter() + 2
            self.query_at = time.perf_counter() + 1
            self.port.configure(state='disabled')
            self.connect_button.configure(text='断开')
        except (OSError, RuntimeError) as exc:
            self.disconnect(f'串口打开失败 · {exc}')

    def disconnect(self, message='离线'):
        if self.link:
            try:
                self.link.send(0xB7, wait=0.15)
            except (OSError, RuntimeError):
                pass
            self.link.close()
            self.link = None
        while not self.serial_events.empty():
            self.serial_events.get_nowait()
        self.port.configure(state='readonly')
        self.connect_button.configure(text='连接')
        self.device_text.configure(text=message)

    def calibrate(self):
        if self.link and self.hello:
            self.link.send(0xB1)
            self.calibrating = True

    def on_packet(self, packet):
        kind, _sequence, payload, _timestamp, _errors = packet
        if kind == 0x90:
            self.performance.strike(payload[0], payload[2])
        elif kind == 0x92:
            self.performance.control(payload[0])
        elif kind in (0x91, 0x93):
            self.serial_events.put(('packet', packet))

    def _poll_serial(self, now):
        while True:
            try:
                event, data = self.serial_events.get_nowait()
            except queue.Empty:
                break
            if event == 'serial_error':
                self.disconnect(f'串口中断 · {data}')
                return
            if data[0] == 0x91:
                self.hello = True
                self.calibrated = bool(data[2][2])
                self.calibrating = not self.calibrated
            elif data[0] == 0x93:
                self.controls = True
        if not self.link:
            return
        if now >= self.query_at and (not self.hello or not self.controls):
            self.query_at = now + 1
            self.link.send(0xB0)
            if not self.controls:
                self.link.send(0xB6)
        if self.calibrating:
            status = '正在校准 · 请松开所有 Pad'
        elif self.hello and self.controls:
            status = f'{self.port.get()} · Pad 与四键就绪'
        elif now < self.connection_deadline:
            status = f'{self.port.get()} · 正在握手'
        elif self.hello:
            status = f'{self.port.get()} · Pad 已连接 / 四键未握手'
        else:
            status = f'{self.port.get()} · 等待 FPGA 响应'
        self.device_text.configure(text=status)

    def apply_bpm(self, _event=None):
        try:
            requested = int(self.bpm.get())
            if requested != self.display_bpm:
                self.performance.set_bpm(requested)
            self.bpm.state(['!invalid'])
        except ValueError:
            self.bpm.set(self.performance.snapshot().bpm)
            self.bpm.state(['invalid'])

    def apply_section(self, _event=None):
        try:
            bars = self.length_box.current() + 1 or None
            self.performance.set_section(int(self.section_field.get()) - 1, bars)
            self.section_field.state(['!invalid'])
        except ValueError:
            state = self.performance.snapshot()
            self.section_field.set(state.section + 1)
            self.section_field.state(['invalid'])
        except OSError:
            messagebox.showinfo('段长', '当前段长已设置，本机偏好未能保存。', parent=self.root)

    def poll(self):
        self._refresh()
        self.timer = self.root.after(33, self.poll)

    def _refresh(self):
        self._poll_serial(time.perf_counter())
        self.calibrate_button.configure(state='normal' if self.link and self.hello else 'disabled')
        self.editor_page.poll()
        if self.active_view != 'studio':
            return
        state = self.performance.snapshot()
        preset, lit, strength = state.preset, state.lit, state.last_strike
        if state.bpm != self.display_bpm:
            self.bpm.set(state.bpm)
            self.display_bpm = state.bpm
        cues = self._teaching_cues(state)
        hot = {cue.pad for cue in cues if state.playing and
               -.10 <= cue.beat - state.beat <= state.bpm * .42 / 60}
        if self.teaching is not None:
            self.previous_step.configure(state='normal' if self.teaching_index and not state.recording else 'disabled')
            self.next_step.configure(state='disabled' if state.recording else 'normal')
        if self.display_section != state.section:
            self.section_field.set(state.section + 1)
            self.display_section = state.section
        if self.display_segment_bars != state.bars:
            self.display_segment_bars = state.bars
            if state.bars is not None:
                self.length_box.current(state.bars - 1)
            else:
                self.length_box.set('选择段长')
        self.section_field.configure(state='disabled' if state.recording else 'normal')
        self.length_box.configure(state='disabled' if state.recording else 'readonly')
        presets = self.performance.presets
        selected = presets[preset]
        choices = tuple(entry.name for entry in presets[len(PRESETS):])
        if choices != self.custom_choices:
            self.custom_choices = choices
            self.custom_box.configure(values=choices, state='readonly' if choices else 'disabled')
        if preset >= len(PRESETS):
            if self.custom_box.current() != preset - len(PRESETS):
                self.custom_box.current(preset - len(PRESETS))
        elif self.custom_box.get() != '自定义预设':
            self.custom_box.set('自定义预设')
        if self.display_preset != selected:
            self.display_preset = selected
            for i, button in enumerate(self.preset_buttons):
                button.configure(bg=selected.color if i == preset else TILE,
                                 fg=BG if i == preset else TEXT)
            for i, (_, _, label, _) in enumerate(self.pads):
                name = selected.pads[i].label
                label.configure(text=name if len(name) <= 16 else name[:15] + '…')
        for index, ((frame, hint, label, meter), velocity) in enumerate(zip(self.pads, lit, strict=True)):
            glowing = bool(velocity)
            tint = selected.color
            color = '#304856' if glowing else TILE
            if self.teaching is not None:
                glowing = glowing or index in hot or index == self.hovered_pad
                tint = PAD_COLORS[index]
                color = PAD_GLOWS[index] if glowing else TILE
            frame.configure(bg=color, highlightbackground=tint if glowing else '#3b4858')
            hint.configure(bg=color, fg=tint if glowing else MUTED)
            label.configure(bg=color)
            meter.delete('all')
            if velocity:
                meter.create_rectangle(0, 0, meter.winfo_width() * velocity / 127, 3,
                                       fill=tint, outline='')
        self.strength.configure(text=f'力度  {strength[1]:3d} / 127' if strength else '力度  —')
        self.buttons[1].configure(text='KEY1  /  F2     ' + ('暂停' if state.playing else '播放'),
                                  state='normal' if state.bars else 'disabled')
        recording = state.recording and not state.counting_in
        record_label = f'结束第 {len(state.draft.takes) + 1} 轮' if recording else '录制'
        self.buttons[2].configure(text='KEY2  /  F3     ' + record_label,
                                  fg=RED if recording else TEXT,
                                  state='normal' if state.bars else 'disabled')
        pending = state.unplaced.takes[-1] if state.unplaced.pending else None
        cycle_label = '关循环' if pending and pending.repeat else '循环本轮'
        self.buttons[3].configure(text='KEY3  /  F4     ' + cycle_label,
                                  state='normal' if pending and state.bars and not state.recording else 'disabled',
                                  fg=ACCENT if pending and pending.repeat else TEXT)
        for button, allowed in ((self.draft_undo, state.undo), (self.draft_redo, state.redo),
                                (self.import_button, bool(state.unplaced.takes))):
            button.configure(state='normal' if allowed and not state.recording else 'disabled')
        self.transport_text.configure(text=f'第 {state.section + 1} 段', fg=RED if recording else TEXT)
        self._draw_timeline(state, selected.color, cues, hot)

    def _draw_timeline(self, state, color, cues, hot):
        canvas = self.timeline
        canvas.delete('all')
        if state.bars is None:
            return
        width = max(1, canvas.winfo_width() - 4)
        bars = state.bars
        offset = state.section * bars
        first = offset * BEATS_PER_BAR
        end = first + bars * BEATS_PER_BAR
        beat_width = width / (bars * BEATS_PER_BAR)
        bar_width = beat_width * BEATS_PER_BAR
        for bar in range(bars):
            absolute = offset + bar
            x = 2 + bar * bar_width
            current = (state.playing and not state.counting_in and
                       int(state.beat) // BEATS_PER_BAR == absolute)
            canvas.create_rectangle(x, 8, x + bar_width - 3, 34, outline='',
                                    fill='#3d5360' if current else TILE, tags='bar_cell')
            canvas.create_text(x + 6, 19, anchor='w', text=str(absolute + 1), fill=TEXT,
                               font=(MONO, 10), tags='bar_label')
            for tick in range(1, BEATS_PER_BAR):
                tick_x = x + tick * beat_width
                canvas.create_line(tick_x, 27, tick_x, 33, fill='#657485')
        for hits, tint in ((draft_hits(state.unplaced, first, end), color), (state.captured, RED)):
            for hit in hits:
                if first <= hit.beat < end:
                    x = 2 + (hit.beat - first) * beat_width
                    canvas.create_line(x, 30, x, 34, fill=tint, width=2)
        rows = {}
        for cue in cues:
            slot = rows.get(cue.beat, 0)
            rows[cue.beat] = slot + 1
            x = 2 + (cue.beat - first) * beat_width
            y = 44 + 9 * slot
            active = cue.pad in hot and -.10 <= cue.beat - state.beat <= state.bpm * .42 / 60
            canvas.create_rectangle(x, y, x + 7, y + 7, fill=PAD_COLORS[cue.pad],
                                    outline=TEXT if active else '', tags=('teaching_cue', f'pad:{cue.pad}'))
        x = 2 + (state.beat - first) * beat_width
        if 2 <= x <= width + 2:
            height = 64 if self.teaching is not None else 36
            canvas.create_line(x, 5, x, height, fill=color if state.playing else MUTED, width=2)

    def close(self):
        if self.editor_page.task is not None:
            messagebox.showinfo('文件处理中', '请等待工程保存或音频导出完成', parent=self.root)
            return
        project = self.performance.project_snapshot()[0]
        if project != self.editor_page.saved and not messagebox.askyesno(
                '退出 Pad Studio', '当前作品有未保存的修改。仍要退出？', parent=self.root, default='no'):
            return
        self.root.after_cancel(self.timer)
        self.ai_page.close()
        self.disconnect()
        self.performance.close()
        self.root.destroy()


def main():
    root = tk.Tk()
    root.withdraw()
    try:
        performance = Performance(PadMixer())
    except Exception as exc:
        messagebox.showerror('MIDI16', f'无法打开音频引擎。\n{exc}')
        root.destroy()
        raise SystemExit(1) from exc
    Desktop(root, performance)
    root.deiconify()
    root.mainloop()


if __name__ == '__main__':
    main()
