"""Windows desktop music host. No browser, cloud account or MIDI driver required."""
import argparse
import json
import queue
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from music_core import (DEFAULT_NOTES,PAD_CHANNELS,FrameParser,SoundEngine,note_name,
                        load_score,validate_score,render_score,practice_summary)

ROOT=Path(__file__).resolve().parent.parent

class SerialLink:
    def __init__(self,port,ui_queue,audio,on_packet=None):
        import serial
        self.port=serial.Serial(port,115200,timeout=0.01,write_timeout=0.2)
        self.events=ui_queue;self.audio=audio;self.outgoing=queue.Queue(maxsize=128)
        self.on_packet=on_packet
        self.stop_event=threading.Event();self.parser=FrameParser()
        self.thread=threading.Thread(target=self.run,daemon=True)
        self.thread.start()
    def send(self,command,wait=0):
        sent=threading.Event() if wait else None
        try:self.outgoing.put_nowait((bytes([command]),sent))
        except queue.Full:raise RuntimeError('串口发送队列满，请停止并重新连接')
        if sent is not None:
            sent.wait(wait)
    def run(self):
        try:
            while not self.stop_event.is_set():
                for _ in range(16):
                    try:command,sent=self.outgoing.get_nowait()
                    except queue.Empty:break
                    self.port.write(command)
                    if sent is not None:sent.set()
                data=self.port.read(self.port.in_waiting or 1)
                for kind,seq,payload in self.parser.feed(data):
                    timestamp=time.perf_counter()
                    if kind==0x90 and self.audio:self.audio.play(payload[1],payload[2])
                    packet=(kind,seq,payload,timestamp,self.parser.errors)
                    if self.on_packet:self.on_packet(packet)
                    else:self.events.put(('packet',packet))
        except Exception as exc:
            if not self.stop_event.is_set():self.events.put(('serial_error',str(exc)))
        finally:self.port.close()
    def close(self):
        self.stop_event.set();self.thread.join(timeout=1)
        if self.thread.is_alive():self.port.close()

class App:
    def __init__(self,window):
        self.window=window;window.title('FPGA 音乐实验：四格晨光');window.geometry('1100x850')
        self.events=queue.Queue();self.link=None;self.audio=None
        self.notes=DEFAULT_NOTES.copy();self.version=0;self.mode=2;self.calibrated=False
        self.board_seen=False;self.score=load_score(ROOT/'scores/morning_grid.json')
        self.jobs=[];self.practice_start=None;self.performed=[];self.summary=None
        self.query_due=time.perf_counter();self.ai_busy=False;self.packet_count=0
        self.build_ui();self.refresh_ports();self.show_score()
        try:self.audio=SoundEngine();self.log('本地声音已初始化。先点击“试听短曲”，无需连接开发板。')
        except Exception as exc:self.log('音频初始化失败：'+str(exc))
        window.protocol('WM_DELETE_WINDOW',self.close)
        window.after(10,self.poll)
    def build_ui(self):
        top=ttk.Frame(self.window,padding=8);top.pack(fill='x')
        ttk.Label(top,text='COM口').pack(side='left')
        self.port=tk.StringVar();self.port_box=ttk.Combobox(top,textvariable=self.port,width=14)
        self.port_box.pack(side='left',padx=4)
        ttk.Button(top,text='刷新',command=self.refresh_ports).pack(side='left')
        ttk.Button(top,text='连接',command=self.connect).pack(side='left',padx=4)
        ttk.Button(top,text='断开',command=self.disconnect).pack(side='left')
        self.status=tk.StringVar(value='未连接：屏幕上的垫可本地试音，不能据此证明 FPGA 正常')
        ttk.Label(self.window,textvariable=self.status,wraplength=1050).pack(anchor='w',padx=10)
        controls=ttk.Frame(self.window,padding=8);controls.pack(fill='x')
        for title,cmd in [('演奏模式',0xB2),('配置模式',0xB3),('原监测模式',0xB4),
                          ('查询配置',0xB0),('单帧01',1),('连续02',2),('停止原始帧03',3)]:
            ttk.Button(controls,text=title,command=lambda c=cmd:self.send(c)).pack(side='left',padx=2)
        ttk.Button(controls,text='空载重新校准',command=self.calibrate).pack(side='left',padx=2)
        middle=ttk.Frame(self.window,padding=8);middle.pack(fill='both',expand=True)
        left=ttk.LabelFrame(middle,text='物理垫 P0~P15：点击仅为电脑本地试音',padding=6)
        left.pack(side='left',fill='both',expand=True)
        self.pad_buttons=[]
        for p in range(16):
            b=tk.Button(left,text=self.pad_text(p),width=15,height=3,
                        command=lambda p=p:self.local_pad(p),bg='#eaf1fa')
            b.grid(row=p//4,column=p%4,padx=3,pady=3,sticky='nsew');self.pad_buttons.append(b)
        for i in range(4):left.columnconfigure(i,weight=1);left.rowconfigure(i,weight=1)
        right=ttk.LabelFrame(middle,text='短曲与练习',padding=8);right.pack(side='right',fill='both',expand=True,padx=8)
        self.guide=tk.StringVar(value='每拍 0.75 秒，先按 P0、P1、P2、P4 试奏第一小节')
        ttk.Label(right,textvariable=self.guide,wraplength=430).pack(fill='x')
        bar=ttk.Frame(right);bar.pack(fill='x',pady=6)
        for title,fn in [('试听短曲',lambda:self.play_score(False)),('跟奏练习',lambda:self.play_score(True)),
                         ('停止',self.stop_playback),('恢复示例曲',self.default_score)]:
            ttk.Button(bar,text=title,command=fn).pack(side='left',padx=2)
        filebar=ttk.Frame(right);filebar.pack(fill='x')
        ttk.Button(filebar,text='加载乐谱JSON',command=self.open_score).pack(side='left')
        ttk.Button(filebar,text='保存当前乐谱',command=self.save_score).pack(side='left',padx=4)
        self.score_text=tk.Text(right,height=15,width=46,wrap='word');self.score_text.pack(fill='both',expand=True,pady=5)
        ai=ttk.LabelFrame(self.window,text='可选：在线 AI 创作（基础发声无需 API）',padding=8);ai.pack(fill='x',padx=8)
        self.prompt=tk.StringVar(value='创作轻快、容易用单手演奏的四小节旋律，速度为每分钟80拍。')
        ttk.Entry(ai,textvariable=self.prompt).pack(side='left',fill='x',expand=True)
        self.ai_button=ttk.Button(ai,text='调用AI生成短曲',command=self.compose);self.ai_button.pack(side='left',padx=5)
        self.raw=tk.StringVar(value='原始 ADC：尚未接收。需要时点击“连续02”，演奏无需连续原始帧。')
        ttk.Label(self.window,textvariable=self.raw,wraplength=1050).pack(anchor='w',padx=10,pady=4)
        self.logbox=tk.Text(self.window,height=8,wrap='word');self.logbox.pack(fill='x',padx=8,pady=6)
    def pad_text(self,p):return f'P{p} / CH{PAD_CHANNELS[p]}\n{note_name(self.notes[p])} ({self.notes[p]})'
    def log(self,text):
        self.logbox.insert('end',time.strftime('%H:%M:%S')+' '+text+'\n');self.logbox.see('end')
    def refresh_ports(self):
        try:
            from serial.tools import list_ports
            ports=[p.device for p in list_ports.comports()]
            self.port_box['values']=ports
            if ports and not self.port.get():self.port.set(ports[0])
        except ImportError:self.log('缺少 pyserial，请先运行 install_windows.bat')
    def connect(self):
        if self.link:return
        if not self.audio:
            messagebox.showerror('音频未就绪','请先解决日志中的音频错误，再连接硬件。');return
        try:
            self.board_seen=False;self.calibrated=False
            self.link=SerialLink(self.port.get().strip(),self.events,self.audio)
            self.link.send(0xB7);self.link.send(0xB0);self.log('已打开串口，正在查询音乐固件。请保持阵列空载。')
        except Exception as exc:messagebox.showerror('串口连接失败',str(exc))
    def disconnect(self):
        self.stop_playback()
        if self.link:self.link.close();self.link=None
        # Drop packets from the old link after join, before reconnecting.
        retained=[]
        while True:
            try:item=self.events.get_nowait()
            except queue.Empty:break
            if item[0] not in ('packet','serial_error'):retained.append(item)
        for item in retained:self.events.put(item)
        self.board_seen=False;self.calibrated=False;self.status.set('已断开。')
    def send(self,cmd):
        if not self.link:self.log('尚未连接串口。');return
        try:self.link.send(cmd)
        except Exception as exc:self.log(str(exc))
    def calibrate(self):
        if self.link and messagebox.askokcancel('空载校准','请松开全部触点，再点击确定。校准期间不会发声。'):
            self.stop_playback();self.send(0xB1)
    def local_pad(self,p):
        if self.audio:self.audio.play(self.notes[p])
        self.flash(p);self.log(f'电脑本地试音 P{p}：{note_name(self.notes[p])}（不是硬件事件）')
    def flash(self,p):
        self.pad_buttons[p].configure(bg='#ffe39c')
        self.window.after(150,lambda p=p:self.pad_buttons[p].configure(bg='#eaf1fa'))
    def poll(self):
        for _ in range(200):
            try:kind,data=self.events.get_nowait()
            except queue.Empty:break
            if kind=='serial_error':self.log('串口错误：'+data);self.disconnect()
            elif kind=='packet':self.packet(data)
            elif kind=='ai_result':
                self.ai_busy=False;self.ai_button.configure(state='normal')
                try:
                    score=validate_score(data,self.notes);self.stop_playback();self.score=score
                    self.show_score();self.log('在线AI乐谱已验证，可试听或跟奏。')
                except Exception as exc:self.log('AI结果不符合当前配置：'+str(exc))
            elif kind=='ai_error':
                self.ai_busy=False;self.ai_button.configure(state='normal');self.log('AI生成失败：'+data)
        now=time.perf_counter()
        if self.link and now>=self.query_due:
            self.send(0xB5);self.query_due=now+1.0
            if not self.board_seen:self.status.set('串口已打开，但未收到音乐固件配置帧；检查 .sof、COM口和波特率。')
        self.window.after(10,self.poll)
    def packet(self,packet):
        kind,seq,payload,timestamp,errors=packet;self.packet_count+=1
        if kind==0x90:
            pad,note,velocity,version=payload
            self.flash(pad);self.log(f'FPGA敲击 P{pad} → {note_name(note)}，力度 {velocity}，版本 {version}')
            if self.practice_start is not None and timestamp>=self.practice_start:
                self.performed.append((timestamp-self.practice_start,note))
        elif kind==0x91:
            mode,version,ready,selected,hi,lo=payload[:6]
            if self.board_seen and (version!=self.version or (self.practice_start is not None and mode!=2)):
                self.stop_playback();self.log('板子配置或模式发生改变，已停止当前乐谱。')
            old_notes=self.notes
            self.notes=list(payload[6:]);self.version=version;self.mode=mode
            self.calibrated=bool(ready);self.board_seen=True
            for p,b in enumerate(self.pad_buttons):b.configure(text=self.pad_text(p))
            if old_notes!=self.notes:self.show_score()
            name=['监测','配置','演奏'][mode]
            self.status.set(f'音乐固件已连接 | {name}模式 | 空载校准：{"完成" if ready else "进行中"} | '
                            f'选中P{selected} | 配置版本{version} | 丢事件{(hi<<8)|lo} | 解析错误{errors}')
        elif kind==0x80:
            self.raw.set('原始ADC（CH顺序）：'+' '.join(str(x) for x in payload))
    def show_score(self):
        score=self.score;lines=[f'{score["title"]} | 4/4 | BPM {score["bpm"]} | 四小节\n']
        for e in score['events']:
            pads=[str(i) for i,n in enumerate(self.notes) if n==e['note']]
            lines.append(f'第{int(e["beat"]//4)+1}小节 第{e["beat"]%4+1:g}拍：'
                         f'{note_name(e["note"])} / P{"或P".join(pads) if pads else "未配置"} '
                         f'持续{e["duration_beats"]:g}拍')
        self.score_text.delete('1.0','end');self.score_text.insert('end','\n'.join(lines))
    def default_score(self):
        self.stop_playback();self.score=load_score(ROOT/'scores/morning_grid.json');self.show_score()
    def open_score(self):
        path=filedialog.askopenfilename(filetypes=[('JSON score','*.json')])
        if not path:return
        try:
            score=load_score(path,self.notes);self.stop_playback();self.score=score;self.show_score()
        except Exception as exc:messagebox.showerror('乐谱无效',str(exc))
    def save_score(self):
        path=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('JSON score','*.json')])
        if path:Path(path).write_text(json.dumps(self.score,ensure_ascii=False,indent=2),encoding='utf-8')
    def later(self,when,fn):
        delay=max(0,round((when-time.perf_counter())*1000))
        self.jobs.append(self.window.after(delay,fn))
    def stop_playback(self):
        for job in self.jobs:
            try:self.window.after_cancel(job)
            except tk.TclError:pass
        self.jobs=[];self.practice_start=None
        if self.audio:self.audio.stop()
        if self.link:
            try:self.link.send(0xDF)
            except Exception:pass
        self.guide.set('已停止。')
    def play_score(self,practice):
        if not self.audio:messagebox.showerror('音频未就绪','请先解决音频错误。');return
        if practice and not (self.link and self.board_seen and self.calibrated and self.mode==2):
            messagebox.showinfo('尚未就绪','跟奏需要音乐固件已连接、校准完成，并处于演奏模式。');return
        try:validate_score(self.score,self.notes)
        except Exception as exc:messagebox.showerror('音符不匹配',str(exc)+'；请配置音符或重新生成乐谱。');return
        self.stop_playback();self.performed=[];self.summary=None
        period=60/self.score['bpm'];start=time.perf_counter()+(4*period if practice else 0.15)
        if practice:
            self.practice_start=start
            for i in range(4):
                self.later(start-(4-i)*period,lambda i=i:self.guide.set(f'预备：{4-i}'))
        for event in self.score['events']:
            pad=self.notes.index(event['note'])
            def fire(e=event,p=pad):
                self.guide.set(f'第{int(e["beat"]//4)+1}小节：敲 P{p} / {note_name(e["note"])}')
                self.flash(p)
                if practice:self.send(0xC0+p)
                else:self.audio.play(e['note'],e['velocity'])
            self.later(start+event['beat']*period,fire)
        self.later(start+16*period+0.4,lambda:self.finish(practice))
    def finish(self,practice):
        if practice:
            self.summary=practice_summary(self.score,self.performed)
            self.log('练习结果（按串口事件到达时间估计）：'+json.dumps(self.summary,ensure_ascii=False))
            self.guide.set(f'完成：命中{self.summary["matched"]}/{self.summary["expected"]}，'
                           f'漏音{self.summary["missed"]}，额外音{self.summary["extra"]}。容差±350ms。')
            self.practice_start=None;self.send(0xDF)
        else:self.guide.set('试听完成。可以开始跟奏。')
    def compose(self):
        if self.ai_busy:return
        config=Path(__file__).with_name('ai_config.json')
        if not config.is_file():
            messagebox.showinfo('配置AI','复制 ai_config.example.json 为 ai_config.json，填写API地址、模型ID与Key。基础发声无需这一步。');return
        self.stop_playback();self.ai_busy=True;self.ai_button.configure(state='disabled')
        notes=self.notes.copy();request=self.prompt.get()
        self.log('正在请求在线AI，仅发送音符列表、音乐要求和输出格式；演奏发声不等待此请求。')
        def work():
            try:
                from ai_composer import compose
                result=compose(config,notes,request);self.events.put(('ai_result',result))
            except Exception as exc:self.events.put(('ai_error',str(exc)))
        threading.Thread(target=work,daemon=True).start()
    def close(self):
        self.disconnect();self.window.destroy()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--render-demo',metavar='WAV')
    args=parser.parse_args()
    if args.render_demo:
        render_score(load_score(ROOT/'scores/morning_grid.json'),args.render_demo);return
    root=tk.Tk();App(root);root.mainloop()

if __name__=='__main__':main()
