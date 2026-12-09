"""Protocol, score validation and local synthesis; imports need no third parties."""
import array
import json
import math
import sys
import threading
import wave
from pathlib import Path

DEFAULT_NOTES = [60,62,64,65,67,69,71,72,74,76,77,79,81,83,84,86]
PAD_CHANNELS = [0,4,11,15,1,5,10,14,2,6,9,13,3,7,8,12]
SAMPLE_RATE = 44100

def note_name(note):
    return ('C','C#','D','D#','E','F','F#','G','G#','A','A#','B')[note%12]+str(note//12-1)

def xor_bytes(values):
    result=0
    for value in values: result ^= value
    return result

def encode_packet(kind, payload, seq=0):
    body=bytes([kind,len(payload),seq])+bytes(payload)
    return (b'\xaa\x55' if kind==0x80 else b'\xa5\x5a')+body+bytes([xor_bytes(body)])

class FrameParser:
    """Recover from fragmented reads, noise, bad lengths/checksums and mixed frames."""
    def __init__(self):
        self.buffer=bytearray()
        self.errors=0
    def feed(self, data):
        self.buffer.extend(data)
        out=[]
        while len(self.buffer)>=2:
            if self.buffer[:2] not in (b'\xaa\x55',b'\xa5\x5a'):
                del self.buffer[0]
                continue
            if len(self.buffer)<5: break
            kind,length,seq=self.buffer[2:5]
            expected={0x80:16} if self.buffer[:2]==b'\xaa\x55' else {0x90:4,0x91:22,0x92:1,0x93:1}
            if expected.get(kind)!=length:
                self.errors+=1;del self.buffer[0];continue
            size=length+6
            if len(self.buffer)<size:break
            if xor_bytes(self.buffer[2:size])!=0:
                self.errors+=1;del self.buffer[0];continue
            payload=bytes(self.buffer[5:size-1]);del self.buffer[:size]
            if kind==0x90 and not (payload[0]<16 and 48<=payload[1]<=96 and 1<=payload[2]<=127):
                self.errors+=1;continue
            if kind==0x91 and not (payload[0]<=2 and payload[2]<=1 and payload[3]<16
                                   and all(48<=n<=96 for n in payload[6:])):
                self.errors+=1;continue
            if (kind==0x92 and payload[0]>=4) or (kind==0x93 and payload[0]<1):
                self.errors+=1;continue
            out.append((kind,seq,payload))
        return out

def validate_score(score, available_notes):
    """Four bars of 4/4, monophonic, quarter-beat grid, bounded API output."""
    if not isinstance(score,dict):raise ValueError('乐谱必须是 JSON 对象')
    bpm=score.get('bpm')
    if type(bpm) is not int or not 40<=bpm<=160:raise ValueError('BPM 必须是 40~160 的整数')
    if score.get('bars')!=4 or score.get('beats_per_bar')!=4:raise ValueError('第一版要求四小节、4/4 拍')
    events=score.get('events')
    if not isinstance(events,list) or not 1<=len(events)<=64:raise ValueError('音符事件数须为 1~64')
    end=0.0;clean=[]
    for event in events:
        if not isinstance(event,dict):raise ValueError('音符事件必须是对象')
        note=event.get('note');beat=event.get('beat');duration=event.get('duration_beats')
        velocity=event.get('velocity',90)
        if type(note) is not int or note not in available_notes:raise ValueError('曲子含板子未配置的音符')
        if type(velocity) is not int or not 1<=velocity<=127:raise ValueError('力度应为 1~127')
        for value in (beat,duration):
            if type(value) not in (int,float) or not math.isfinite(value) or abs(value*4-round(value*4))>1e-6:
                raise ValueError('节拍与时值必须是有限的 1/4 拍倍数')
        if beat<end-1e-6 or duration<=0 or beat+duration>16+1e-6:raise ValueError('音符重叠或超出 16 拍')
        end=beat+duration
        clean.append(dict(note=note,beat=beat,duration_beats=duration,velocity=velocity))
    if abs(end-16)>1e-6:raise ValueError('最后一个音符应在第 16 拍结束')
    return dict(title=str(score.get('title','AI短曲'))[:80],bpm=bpm,bars=4,beats_per_bar=4,events=clean)

def load_score(path,notes=DEFAULT_NOTES):
    return validate_score(json.loads(Path(path).read_text(encoding='utf-8')),notes)

def pcm_for_note(note,seconds=0.45,volume=0.7,decay=9):
    frequency=440*2**((note-69)/12)
    samples=array.array('h')
    for i in range(int(seconds*SAMPLE_RATE)):
        t=i/SAMPLE_RATE
        attack=min(1,t/0.004)
        envelope=attack*math.exp(-decay*t)*min(1,(seconds-t)/0.015)
        signal=(math.sin(2*math.pi*frequency*t)+0.30*math.sin(2*math.pi*frequency*2*t)
                +0.10*math.sin(2*math.pi*frequency*3*t))
        samples.append(int(max(-32767,min(32767,signal*envelope*volume*18000))))
    if sys.byteorder!='little':samples.byteswap()
    return samples.tobytes()

class SoundEngine:
    def __init__(self):
        import pygame
        self.pg=pygame
        pygame.mixer.init(frequency=SAMPLE_RATE,size=-16,channels=1,buffer=512,allowedchanges=0)
        pygame.mixer.set_num_channels(32)
        self.lock=threading.Lock()
        self.sounds={n:pygame.mixer.Sound(buffer=pcm_for_note(n)) for n in range(48,97)}
    def play(self,note,velocity=90):
        if note not in self.sounds:return
        with self.lock:
            channel=self.pg.mixer.find_channel(True)
            channel.play(self.sounds[note])
            channel.set_volume(velocity/127*0.75)
    def stop(self):
        with self.lock:self.pg.mixer.stop()

def render_score(score,path):
    seconds=60/score['bpm'];size=int((16*seconds+0.6)*SAMPLE_RATE)
    mixed=[0]*size
    for e in score['events']:
        raw=array.array('h');raw.frombytes(pcm_for_note(e['note'],volume=e['velocity']/127))
        if sys.byteorder!='little':raw.byteswap()
        start=round(e['beat']*seconds*SAMPLE_RATE)
        for i,v in enumerate(raw):
            if start+i<size:mixed[start+i]+=v
    audio=array.array('h',(max(-32767,min(32767,v)) for v in mixed))
    if sys.byteorder!='little':audio.byteswap()
    with wave.open(str(path),'wb') as f:
        f.setnchannels(1);f.setsampwidth(2);f.setframerate(SAMPLE_RATE);f.writeframes(audio.tobytes())

def practice_summary(score,performed,tolerance=0.35):
    expected=[(e['beat']*60/score['bpm'],e['note']) for e in score['events']]
    used=set();errors=[];matched=0
    for time,note in expected:
        candidates=[(abs(t-time),i,t-time) for i,(t,n) in enumerate(performed)
                    if i not in used and n==note and abs(t-time)<=tolerance]
        if candidates:
            _,i,error=min(candidates);used.add(i);matched+=1;errors.append(abs(error)*1000)
    return dict(expected=len(expected),matched=matched,missed=len(expected)-matched,
                extra=len(performed)-matched,
                mean_abs_ms=round(sum(errors)/len(errors),1) if errors else None,
                tolerance_ms=int(tolerance*1000))
