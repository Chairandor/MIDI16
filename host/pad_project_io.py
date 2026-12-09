"""Self-contained MIDI16 project files and offline WAV rendering."""
import array
import hashlib
import json
import math
import sys
import tempfile
import wave
import zipfile
from dataclasses import asdict
from pathlib import Path

from music_core import SAMPLE_RATE
from pad_arrange import Batch, Clip, LoopPart, Project, Strike, Track, project_hits, project_voices
from pad_audio import PEDAL_RELEASE_SECONDS, SUSTAIN_PITCHES, SUSTAIN_SECONDS, velocity_gain
from pad_loop import BEATS_PER_BAR
from pad_presets import BUILTIN_VOICES, SAMPLE_ID


def _write_atomic(path, writer):
    path = Path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
    try:
        writer(temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _check_sample(voice, data):
    if not data or len(data) % 2 or hashlib.sha256(data).hexdigest() != voice.removeprefix('user-'):
        raise ValueError('工程内的自定义采样不完整')


def save_project(path, project, sounds):
    custom = sorted(voice for voice in project_voices(project) if SAMPLE_ID.fullmatch(voice))
    for voice in custom:
        if voice not in sounds:
            raise ValueError('保存工程时找不到需要的自定义采样')
        _check_sample(voice, sounds[voice])

    def write(temp):
        manifest = {'version': 2, 'project': asdict(project)}
        with zipfile.ZipFile(temp, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('project.json', json.dumps(manifest, ensure_ascii=False, allow_nan=False))
            for voice in custom:
                archive.writestr(f'samples/{voice}.pcm', sounds[voice])

    _write_atomic(path, write)


def _read_manifest(data):
    def integer(value, lowest):
        if type(value) is not int or value < lowest:
            raise ValueError('工程中的小节或编号无效')
        return value

    def string(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError('工程中的名称无效')
        return value

    def strikes(rows, length, batch_ids):
        hits = []
        for hit in rows:
            beat = hit['beat']
            if type(beat) not in (float, int) or not math.isfinite(beat) or not 0 <= beat < length * BEATS_PER_BAR:
                raise ValueError('工程中的敲击超出片段范围')
            label, velocity, batch = string(hit['label']), integer(hit['velocity'], 1), integer(hit['batch'], 1)
            if velocity > 127 or batch not in batch_ids:
                raise ValueError('工程中的敲击力度或批次无效')
            if not isinstance(hit['voices'], list) or not hit['voices']:
                raise ValueError('工程里的敲击没有音色')
            voices = tuple(string(voice) for voice in hit['voices'])
            if any(voice not in BUILTIN_VOICES and not SAMPLE_ID.fullmatch(voice) for voice in voices):
                raise ValueError('工程中含未知音色')
            duration = hit.get('duration')
            if duration is not None and (type(duration) not in (int, float) or not math.isfinite(duration)
                                         or not 0 < duration <= SUSTAIN_SECONDS):
                raise ValueError('工程中的延音时间无效')
            hits.append(Strike(beat, label, voices, velocity, batch, duration))
        return tuple(sorted(hits, key=lambda hit: hit.beat))

    if not isinstance(data, dict) or data.get('version') not in (1, 2):
        raise ValueError('未知的工程文件版本')
    raw = data['project']
    bpm = integer(raw['bpm'], 40)
    if bpm > 200:
        raise ValueError('工程 BPM 须在 40–200 之间')
    tracks = []
    for item in raw['tracks']:
        clips = []
        for row in item['clips']:
            first, bars = integer(row['start'], 0), integer(row['bars'], 1)
            batches = tuple(Batch(integer(batch['number'], 1), integer(batch['first'], 0),
                                  integer(batch['bars'], 1), batch['repeat']) for batch in row['batches'])
            batch_ids = {batch.number for batch in batches}
            if any(type(batch.repeat) is not bool for batch in batches) or len(batch_ids) != len(batches):
                raise ValueError('工程中的录制批次无效')
            repeat_ids = {batch.number for batch in batches if batch.repeat}
            loops = []
            if data['version'] == 1:
                # V1 materialized every occurrence. Keep those edits intact
                # by treating the saved span of each old loop as one source.
                notes = strikes(row['hits'], bars, batch_ids)
                hits = tuple(hit for hit in notes if hit.batch not in repeat_ids)
                for number in sorted(repeat_ids):
                    source = tuple(hit for hit in notes if hit.batch == number)
                    if source:
                        loops.append(LoopPart(number, 0, bars, 1, source))
                single_bars = bars if hits else 0
            else:
                hits = strikes(row['hits'], bars, batch_ids - repeat_ids)
                seen = set()
                for part in row['loops']:
                    number, period = integer(part['number'], 1), integer(part['bars'], 1)
                    if number not in repeat_ids or number in seen:
                        raise ValueError('工程中的循环批次无效')
                    seen.add(number)
                    position = integer(part['start'], 1 - period)
                    count = integer(part['repeats'], 1)
                    limit = None if part['limit'] is None else integer(part['limit'], 1)
                    loop = LoopPart(number, position, period, count, strikes(part['hits'], period, {number}), limit)
                    if not 0 < loop.end <= bars:
                        raise ValueError('工程中的循环超出片段范围')
                    loops.append(loop)
                single_bars = integer(row['single_bars'], 0)
                if single_bars > bars:
                    raise ValueError('工程中的单次录制超出片段范围')
            clips.append(Clip(first, bars, hits, batches, tuple(loops), single_bars))
        tracks.append(Track(string(item['name']), tuple(clips)))
    tokens = raw.get('imported_takes', [])
    if (not isinstance(tokens, list) or
            any(not isinstance(token, str) or len(token) != 32 or any(c not in '0123456789abcdef' for c in token)
                for token in tokens)):
        raise ValueError('工程的录制来源无效')
    return Project(bpm, tuple(tracks), tuple(tokens))


def load_project(path):
    try:
        with zipfile.ZipFile(path) as archive:
            project = _read_manifest(json.loads(archive.read('project.json')))
            sounds = {}
            for voice in project_voices(project):
                if SAMPLE_ID.fullmatch(voice):
                    pcm = archive.read(f'samples/{voice}.pcm')
                    _check_sample(voice, pcm)
                    sounds[voice] = pcm
    except (KeyError, TypeError, AttributeError, OverflowError, zipfile.BadZipFile, UnicodeError) as exc:
        raise ValueError('无法读取工程文件或其中的采样') from exc
    return project, sounds


def export_wav(path, project, sounds):
    hits = project_hits(project)
    if not hits:
        raise ValueError('当前作品中没有可以导出的敲击')
    sources = {}
    for voice in project_voices(project):
        if voice not in sounds:
            raise ValueError('导出时发现缺失音色')
        pcm = array.array('h', sounds[voice])
        if sys.byteorder != 'little':
            pcm.byteswap()
        sources[voice] = pcm

    frames_per_beat = SAMPLE_RATE * 60 / project.bpm
    events = []
    release = round(PEDAL_RELEASE_SECONDS * SAMPLE_RATE)
    for hit in hits:
        start = round(hit.beat * frames_per_beat)
        gain = velocity_gain(hit.velocity, len(hit.voices))
        for voice in hit.voices:
            length, fade = len(sources[voice]), 0
            if hit.duration is not None and voice in SUSTAIN_PITCHES:
                cutoff = round(hit.duration * SAMPLE_RATE)
                if cutoff < length:
                    length = min(length, cutoff + release)
                    fade = length - cutoff
            events.append((start, gain, sources[voice], length, fade))
    end = max(round(project.end_bar * BEATS_PER_BAR * frames_per_beat),
              max(start + length for start, _, _, length, _ in events))

    def write(temp):
        block_size = 4096
        cursor = 0
        active = []
        with wave.open(str(temp), 'wb') as stream:
            stream.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
            for first in range(0, end, block_size):
                limit = min(first + block_size, end)
                while cursor < len(events) and events[cursor][0] < limit:
                    active.append(events[cursor])
                    cursor += 1
                block = [0.0] * (limit - first)
                for start, gain, pcm, length, fade in active:
                    src_start = max(first - start, 0)
                    src_end = min(limit - start, length)
                    dest = start + src_start - first
                    full_end = min(src_end, length - fade)
                    for i in range(src_start, full_end):
                        block[dest] += pcm[i] * gain
                        dest += 1
                    for i in range(max(src_start, full_end), src_end):
                        block[dest] += pcm[i] * gain * (length - i) / fade
                        dest += 1
                active = [event for event in active if event[0] + event[3] > limit]
                frames = array.array('h', (round(max(-32768, min(32767, sample))) for sample in block))
                if sys.byteorder != 'little':
                    frames.byteswap()
                stream.writeframesraw(frames.tobytes())

    _write_atomic(path, write)
