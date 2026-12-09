"""Local preset and sample storage for the desktop pad."""
import hashlib
import json
import os
import re
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path

from music_core import SAMPLE_RATE
from pad_audio import NOTE_PITCHES, PEDAL_VOICE, PRESETS, SUSTAIN_PITCHES, Pad, Preset
from pad_loop import MAX_BARS


USER_ROOT = Path(__file__).with_name('user_presets')
USER_COLOR = '#a7d98b'
BUILTIN_VOICES = (frozenset(voice for preset in PRESETS for pad in preset.pads for voice in pad.voices)
                  | NOTE_PITCHES.keys() | SUSTAIN_PITCHES.keys())
PRESET_VOICES = (BUILTIN_VOICES.difference(SUSTAIN_PITCHES) | {PEDAL_VOICE})

SAMPLE_ID = re.compile(r'user-[a-f0-9]{64}')


@dataclass(frozen=True)
class ImportedSample:
    label: str
    pcm: bytes

    @property
    def voice(self):
        return 'user-' + hashlib.sha256(self.pcm).hexdigest()


class PresetBank:
    def __init__(self, root=USER_ROOT):
        self.root = Path(root)
        self.file = self.root / 'presets.json'
        self.custom = ()
        self.samples = {}
        self.error = ''
        self._saved = None
        try:
            self._saved = self._read()
            if self._saved is not None:
                self.custom, self.samples = self._decode(self._saved)
        except (OSError, ValueError, TypeError):
            self.error = '无法读取本机自定义预设'

    def preferred_segment_bars(self):
        try:
            bars = int((self.root / 'segment-length.txt').read_text(encoding='ascii'))
        except (OSError, ValueError):
            return None
        return bars if 1 <= bars <= MAX_BARS else None

    def save_segment_bars(self, bars):
        path = self.root / 'segment-length.txt'
        self._atomic_write(path, lambda temp: temp.write_text(f'{bars}\n', encoding='ascii'))

    def _read(self):
        try:
            return self.file.read_bytes()
        except FileNotFoundError:
            return None

    @staticmethod
    def _decode(raw):
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('未知的预设文件版本')
        samples = data.get('samples')
        rows = data.get('presets')
        if not isinstance(samples, dict) or not isinstance(rows, list):
            raise ValueError('预设结构不完整')
        if any(not SAMPLE_ID.fullmatch(voice) or not isinstance(label, str) or not label.strip()
               for voice, label in samples.items()):
            raise ValueError('无效的采样条目')
        voices = PRESET_VOICES | samples.keys()
        presets = []
        names = {preset.name.casefold() for preset in PRESETS}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('无效的预设条目')
            name, pads = row.get('name'), row.get('pads')
            if not isinstance(name, str) or not name.strip() or name.casefold() in names:
                raise ValueError('预设名称为空或重复')
            if not isinstance(pads, list) or len(pads) != 16:
                raise ValueError('每个预设须包含 16 个 Pad')
            names.add(name.casefold())
            decoded = []
            for pad in pads:
                if not isinstance(pad, dict):
                    raise ValueError('无效的 Pad 条目')
                label, sounds = pad.get('label'), pad.get('voices')
                if not isinstance(label, str) or not label.strip() or not isinstance(sounds, list) or not sounds:
                    raise ValueError('Pad 必须有名称和音色')
                if any(not isinstance(sound, str) or sound not in voices for sound in sounds):
                    raise ValueError('Pad 引用了未知音色')
                if PEDAL_VOICE in sounds and sounds != [PEDAL_VOICE]:
                    raise ValueError('延音踏板须单独分配一个 Pad')
                decoded.append(Pad(label, tuple(sounds)))
            presets.append(Preset(name, '自定义', USER_COLOR, tuple(decoded)))
        return tuple(presets), dict(samples)

    def sample_path(self, voice):
        return self.root / 'samples' / f'{voice}.wav'

    @staticmethod
    def _atomic_write(path, write):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temp = Path(file.name)
        try:
            write(temp)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def save_preset(self, preset, index=None, sample=None):
        if self.error:
            raise ValueError(self.error)
        updated = list(self.custom)
        if index is None:
            updated.append(preset)
        else:
            updated[index] = preset
        samples = dict(self.samples)
        if sample:
            if not sample.pcm or len(sample.pcm) % 2:
                raise ValueError('音频不能为空')
            samples.setdefault(sample.voice, sample.label)
        data = {
            'version': 1, 'samples': samples,
            'presets': [{'name': entry.name, 'pads': [{'label': p.label, 'voices': list(p.voices)}
                                                     for p in entry.pads]} for entry in updated],
        }
        raw = (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        decoded, sounds = self._decode(raw)

        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / '.write.lock').open('a+b') as lock:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self._read() != self._saved:
                raise ValueError('预设已在另一个窗口更新，请重新打开后再编辑')
            if sample:
                path = self.sample_path(sample.voice)
                if not path.is_file():
                    def write_wave(temp):
                        with wave.open(str(temp), 'wb') as sound:
                            sound.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
                            sound.writeframes(sample.pcm)
                    self._atomic_write(path, write_wave)
            self._atomic_write(self.file, lambda temp: temp.write_bytes(raw))
        self.custom, self.samples, self._saved = decoded, sounds, raw
        return len(updated) - 1 if index is None else index
