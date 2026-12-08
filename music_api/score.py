"""Score validation and optional local WAV preview, extracted from music_core."""
import array
import math
import sys
import wave
SAMPLE_RATE = 44100
DEFAULT_NOTES = [60,62,64,65,67,69,71,72,74,76,77,79,81,83]

def note_name(note):
    return ('C','C#','D','D#','E','F','F#','G','G#','A','A#','B')[note%12]+str(note//12-1)

def validate_score(score, available_notes):
    """Bounded 4/4 scores, monophonic, quarter-beat grid."""
    if not isinstance(score,dict):raise ValueError('乐谱必须是 JSON 对象')
    bpm=score.get('bpm')
    if type(bpm) is not int or not 40<=bpm<=160:raise ValueError('BPM 必须是 40~160 的整数')
    bars=score.get('bars')
    if type(bars) is not int or not 1<=bars<=16 or score.get('beats_per_bar')!=4:
        raise ValueError('要求1~16小节、4/4拍')
    total_beats=bars*4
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
        if beat<end-1e-6 or duration<=0 or beat+duration>total_beats+1e-6:raise ValueError('音符重叠或超出乐曲总拍数')
        end=beat+duration
        clean.append(dict(note=note,beat=beat,duration_beats=duration,velocity=velocity))
    rest=score.get('ending_rest_beats',0)
    if type(rest) not in (int,float) or not math.isfinite(rest) or rest<0 or abs(rest*4-round(rest*4))>1e-6:
        raise ValueError('末尾休止必须是非负、有限的1/4拍倍数')
    if abs(end+rest-total_beats)>1e-6:raise ValueError('最后一个音符及末尾休止应在乐曲总拍数处结束')
    result=dict(title=str(score.get('title','AI短曲'))[:80],bpm=bpm,bars=bars,beats_per_bar=4,events=clean)
    if rest:result['ending_rest_beats']=rest
    return result

def pcm_for_note(note,seconds=0.45,volume=0.7):
    frequency=440*2**((note-69)/12)
    samples=array.array('h')
    for i in range(int(seconds*SAMPLE_RATE)):
        t=i/SAMPLE_RATE
        attack=min(1,t/0.004)
        envelope=attack*math.exp(-9*t)*min(1,(seconds-t)/0.015)
        signal=(math.sin(2*math.pi*frequency*t)+0.30*math.sin(2*math.pi*frequency*2*t)
                +0.10*math.sin(2*math.pi*frequency*3*t))
        samples.append(int(max(-32767,min(32767,signal*envelope*volume*18000))))
    if sys.byteorder!='little':samples.byteswap()
    return samples.tobytes()

def render_score(score,path):
    seconds=60/score['bpm'];size=int((score['bars']*score['beats_per_bar']*seconds+0.6)*SAMPLE_RATE)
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
