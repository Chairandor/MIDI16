"""MIDI16 desktop pad. Serial input and loop audio run independently of Tk."""
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from music_app import SerialLink
from pad_audio import PRESETS, PadMixer
from pad_loop import BEATS, Loop


KEYS = '1234qwerasdfzxcv'
BG, PANEL, TILE = '#101318', '#181d25', '#222b36'
TEXT, MUTED, ACCENT, RED = '#eef2f7', '#a2afc0', '#5fe0bc', '#ff858c'
UI_FONT = 'Segoe UI'
MONO = 'Consolas'


class Performance:
    def __init__(self, audio):
        self.audio = audio
        self.loop = Loop()
        self.preset = 0
        self.metronome = False
        self.held = [(0.0, 0)] * 16
        self.last_strike = None
        self.lock = threading.Lock()
        self.quit = threading.Event()
        self.worker = threading.Thread(target=self._run, name='loop-audio', daemon=True)
        self.worker.start()

    def _run(self):
        while not self.quit.wait(0.003):
            with self.lock:
                self._advance(time.perf_counter())

    def _advance(self, now):
        due, clicks = self.loop.advance(now, self.metronome)
        for hit in due:
            self.audio.play(hit.voices, hit.velocity, loop=True)
        if clicks:
            self.audio.metronome()

    def strike(self, pad, velocity):
        with self.lock:
            now = time.perf_counter()
            self._advance(now)
            voices = PRESETS[self.preset].pads[pad].voices
            self.audio.play(voices, velocity)
            self.loop.hit(voices, velocity, now)
            self.held[pad] = (now, velocity)
            self.last_strike = (pad, velocity)

    def control(self, key):
        with self.lock:
            now = time.perf_counter()
            self._advance(now)
            if key == 0:
                self.preset = (self.preset + 1) % len(PRESETS)
            elif key == 1:
                self.loop.toggle_play(now)
                if not self.loop.playing:
                    self.audio.pause_loop()
            elif key == 2:
                self.loop.toggle_record(now)
            elif key == 3:
                self.loop.toggle_history()

    def reset_loop(self):
        with self.lock:
            self.loop.reset()
            self.audio.pause_loop()

    def select(self, preset):
        with self.lock:
            self.preset = preset

    def set_bpm(self, bpm):
        with self.lock:
            now = time.perf_counter()
            self._advance(now)
            self.loop.change_bpm(bpm, now)

    def set_metronome(self, enabled):
        with self.lock:
            self.metronome = enabled

    def snapshot(self):
        with self.lock:
            now = time.perf_counter()
            loop = self.loop
            return (self.preset, loop.playing, loop.recording_state(now),
                    loop.beat_at(now) % BEATS, loop.events, tuple(loop.take),
                    loop.redo is not None, loop.previous is not None,
                    tuple(v if now - t < 0.17 else 0 for t, v in self.held), self.last_strike)

    def close(self):
        self.quit.set()
        self.worker.join()
        self.audio.close()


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
        self.label(header, '8 拍 / 4×4', 11, MUTED, family=MONO).pack(side='right')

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
        self.button(device, '重置循环', self.performance.reset_loop).pack(side='left', padx=(0, 8))
        self.device_text = self.label(device, '离线 · 鼠标或键盘可演奏', color=MUTED, bg=PANEL)
        self.device_text.pack(side='left')

        main = tk.Frame(self.root, bg=BG)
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
            self.pads.append((pad, hint, label, meter))

        side = tk.Frame(main, bg=PANEL, padx=13, pady=10)
        side.grid(row=0, column=1, sticky='nsew')
        self.label(side, '演奏预设', 12, MUTED, PANEL).pack(fill='x', pady=(0, 5))
        for i, preset in enumerate(PRESETS):
            button = self.button(side, f'{preset.name}  ·  {preset.detail}',
                                 lambda index=i: self.performance.select(index))
            button.pack(fill='x', pady=2)
            self.preset_buttons.append(button)

        self.label(side, '板载按键 / 电脑快捷键', 11, MUTED, PANEL).pack(fill='x', pady=(13, 5))
        for i, action in enumerate(('切换预设', '播放', '录制', '撤回')):
            button = self.button(side, f'KEY{i}  /  F{i+1}     {action}',
                                 lambda key=i: self.performance.control(key))
            button.pack(fill='x', pady=2)
            self.buttons.append(button)

        self.strength = self.label(side, '力度  —', 10, MUTED, PANEL, MONO)
        self.strength.pack(fill='x', pady=(9, 0))

        transport = tk.Frame(self.root, bg=PANEL, padx=12, pady=7)
        transport.pack(fill='x', padx=22, pady=(0, 15))
        top = tk.Frame(transport, bg=PANEL)
        top.pack(fill='x')
        self.transport_text = self.label(top, '暂停', size=12, bg=PANEL)
        self.transport_text.pack(side='left')
        self.tick_option = tk.BooleanVar(value=True)
        self.performance.set_metronome(True)
        tk.Checkbutton(top, text='节拍器', variable=self.tick_option, bg=PANEL, fg=TEXT,
                       activebackground=PANEL, activeforeground=ACCENT, selectcolor=TILE,
                       command=lambda: self.performance.set_metronome(self.tick_option.get()),
                       font=(UI_FONT, 10), bd=0).pack(side='right', padx=(10, 0))
        self.label(top, 'BPM', 10, MUTED, PANEL, MONO).pack(side='right', padx=(0, 5))
        self.bpm = ttk.Spinbox(top, from_=40, to=200, width=5, command=self.apply_bpm)
        self.bpm.set(self.performance.loop.bpm)
        self.bpm.pack(side='right')
        self.bpm.bind('<Return>', self.apply_bpm)
        self.bpm.bind('<FocusOut>', self.apply_bpm)
        self.timeline = tk.Canvas(transport, height=40, bg=PANEL, bd=0, highlightthickness=0)
        self.timeline.pack(fill='x', pady=(4, 0))

    def key_press(self, event):
        key = event.keysym.lower()
        if key in ('f1', 'f2', 'f3', 'f4'):
            if key not in self.keys_down:
                self.performance.control(int(key[1]) - 1)
            self.keys_down.add(key)
            return 'break'
        if key in KEYS and len(key) == 1 and event.widget not in (self.bpm, self.port):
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
            self.device_text.configure(text='未找到串口 · 连接硬件后点刷新')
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

    def disconnect(self, message='离线 · 鼠标或键盘可演奏'):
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
            self.performance.set_bpm(int(self.bpm.get()))
            self.bpm.state(['!invalid'])
        except ValueError:
            self.bpm.set(self.performance.loop.bpm)
            self.bpm.state(['invalid'])

    def poll(self):
        self._poll_serial(time.perf_counter())
        self.calibrate_button.configure(state='normal' if self.link and self.hello else 'disabled')
        preset, playing, recording, phase, events, take, redo, undo, lit, strength = self.performance.snapshot()
        selected = PRESETS[preset]
        if self.display_preset != preset:
            self.display_preset = preset
            for i, button in enumerate(self.preset_buttons):
                button.configure(bg=selected.color if i == preset else TILE,
                                 fg=BG if i == preset else TEXT)
            for i, (_, _, label, _) in enumerate(self.pads):
                label.configure(text=selected.pads[i].label)
        for (frame, hint, label, meter), velocity in zip(self.pads, lit, strict=True):
            color = '#304856' if velocity else TILE
            frame.configure(bg=color, highlightbackground=selected.color if velocity else '#3b4858')
            hint.configure(bg=color, fg=selected.color if velocity else MUTED)
            label.configure(bg=color)
            meter.delete('all')
            if velocity:
                meter.create_rectangle(0, 0, meter.winfo_width() * velocity / 127, 3,
                                       fill=selected.color, outline='')
        self.strength.configure(text=f'力度  {strength[1]:3d} / 127' if strength else '力度  —')
        self.buttons[1].configure(text='KEY1  /  F2     ' + ('暂停' if playing else '播放'))
        record_label = {'armed': '取消待录', 'recording': '结束录制', 'idle': '录制'}[recording]
        self.buttons[2].configure(text='KEY2  /  F3     ' + record_label,
                                  fg=RED if recording != 'idle' else TEXT)
        self.buttons[3].configure(text='KEY3  /  F4     ' + ('重做' if redo else '撤回'),
                                  state='normal' if recording == 'idle' and (undo or redo) else 'disabled')
        state = {'armed': '等待下一轮', 'recording': '录制中',
                 'idle': '播放中' if playing else '暂停'}[recording]
        self.transport_text.configure(text=f'{state}   ·   {len(events) + len(take)} 个击打',
                                      fg=RED if recording != 'idle' else TEXT)
        self._draw_timeline(phase, events, take, selected.color, playing)
        self.timer = self.root.after(33, self.poll)

    def _draw_timeline(self, phase, events, take, color, playing):
        canvas = self.timeline
        canvas.delete('all')
        width = max(1, canvas.winfo_width() - 4)
        segment = width / BEATS
        for beat in range(BEATS):
            x = 2 + beat * segment
            canvas.create_rectangle(x, 8, x + segment - 3, 34, outline='',
                                    fill='#3d5360' if beat == int(phase) and playing else TILE)
            canvas.create_text(x + 9, 22, anchor='w', text=str(beat + 1),
                               fill=TEXT if beat in (0, 4) else MUTED, font=(MONO, 10))
        for hits, tint in ((events, color), (take, RED)):
            for hit in hits:
                x = 2 + hit.beat * segment
                canvas.create_line(x, 30, x, 34, fill=tint, width=2)
        x = 2 + phase * segment
        canvas.create_line(x, 5, x, 36, fill=color if playing else MUTED, width=2)

    def close(self):
        self.root.after_cancel(self.timer)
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
