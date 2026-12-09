"""Validate variable-length scores for the Pad Studio assistant."""
import json
import math
from pathlib import Path

from music_core import DEFAULT_NOTES
from pad_loop import MAX_BARS


def validate_score(score, available_notes):
    """Bounded 4/4 scores, monophonic, quarter-beat grid."""
    if not isinstance(score,dict):raise ValueError('乐谱必须是 JSON 对象')
    bpm=score.get('bpm')
    if type(bpm) is not int or not 40<=bpm<=160:raise ValueError('BPM 必须是 40~160 的整数')
    bars=score.get('bars')
    if type(bars) is not int or not 1<=bars<=MAX_BARS or score.get('beats_per_bar')!=4:
        raise ValueError(f'要求1~{MAX_BARS}小节、4/4拍')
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


def load_score(path,notes=DEFAULT_NOTES):
    return validate_score(json.loads(Path(path).read_text(encoding='utf-8')),notes)


def imported_source(raw):
    """Retain attribution on round-trip, without treating user declarations as verified."""
    source={'kind':'用户导入JSON / 来源声明未联网核验','adaptation':'用户提供的教学乐谱'}
    original=raw.get('_source') if isinstance(raw,dict) else None
    if isinstance(original,dict):
        for key in ('title','composer','license','attribution','adaptation','source_url','midi_url'):
            if isinstance(original.get(key),str):source[key]=original[key][:1500]
    return source
