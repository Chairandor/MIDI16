"""Preloaded presets and a polyphonic mixer for the desktop pad."""
from array import array
from dataclasses import dataclass
import os
import sys
from pathlib import Path
from time import perf_counter

from music_core import DEFAULT_NOTES, SAMPLE_RATE, note_name, pcm_for_note


@dataclass(frozen=True)
class Pad:
    label: str
    voices: tuple[str, ...]


@dataclass(frozen=True)
class Preset:
    name: str
    detail: str
    color: str
    pads: tuple[Pad, ...]


def drums(name, detail, color, labels, samples):
    return Preset(name, detail, color, tuple(
        Pad(label, (sample,)) for label, sample in zip(labels, samples, strict=True)
    ))


ELECTRONIC = (
    'kicks-deep-01', 'snares-snap-01', 'hats-closed-01', 'hats-open-01',
    'kicks-punch-01', 'claps-classic-01', 'percs-tom-01', 'percs-tom-03',
    'kicks-sub-01', 'snares-body-01', 'percs-shaker-01', 'percs-tick-01',
    'cymbals-crash-01', 'cymbals-ride-01', 'percs-blip-01', 'fx-noise-01',
)
ACOUSTIC = (
    'a-kick', 'a-snare', 'a-hihat-closed', 'a-hihat-open',
    'a-kick-soft', 'a-snare-soft', 'e-percs-tom-01', 'e-percs-tom-03',
    'a-hihat-closed-soft', 'a-hihat-open-soft', 'e-percs-shaker-01', 'e-claps-classic-01',
    'a-crash', 'a-ride', 'a-crash-soft', 'a-ride-soft',
)

CHORDS = (
    ('C', (60, 64, 67)), ('Dm', (62, 65, 69)), ('Em', (64, 67, 71)), ('F', (65, 69, 72)),
    ('G', (55, 59, 62)), ('Am', (57, 60, 64)), ('Bdim', (59, 62, 65)), ('Cmaj7', (60, 64, 67, 71)),
    ('Dm7', (62, 65, 69, 72)), ('Em7', (64, 67, 71, 74)), ('Fmaj7', (65, 69, 72, 76)), ('G7', (55, 59, 62, 65)),
    ('Am7', (57, 60, 64, 67)), ('Bm7♭5', (59, 62, 65, 69)), ('Csus2', (60, 62, 67)), ('Gsus4', (55, 60, 62)),
)


def note_voice(note):
    return f'note-{note}'


MIDI_PITCHES = tuple(range(128))
NOTE_PITCHES = {note_voice(pitch): pitch for pitch in MIDI_PITCHES}
SUSTAIN_PITCHES = {f'{voice}-sustain': pitch for voice, pitch in NOTE_PITCHES.items()}
SUSTAIN_SECONDS = 3.0
PEDAL_RELEASE_SECONDS = .075
PEDAL_VOICE = 'sustain-pedal'
PEDAL = Pad('钢琴延音踏板', (PEDAL_VOICE,))


def sustained_voices(voices):
    return tuple(f'{voice}-sustain' if voice in NOTE_PITCHES else voice for voice in voices)


PRESETS = (
    drums('Acoustic', '原声鼓组', '#5fe0bc',
          ('底鼓', '军鼓', '闭镲', '开镲', '轻底鼓', '轻军鼓', '低通鼓', '高通鼓',
           '轻闭镲', '轻开镲', '沙锤', '拍手', '碎音镲', '叮叮镲', '轻碎音镲', '轻叮叮镲'),
          ACOUSTIC),
    drums('Electronic', '电子鼓组', '#fdba76',
          ('深底鼓', '脆军鼓', '闭镲', '开镲', '重底鼓', '拍手', '低通鼓', '高通鼓',
           '低频底鼓', '厚军鼓', '沙锤', '咔嗒', '碎音镲', '叮叮镲', '电子音', '噪声'),
          tuple(f'e-{sample}' for sample in ELECTRONIC)),
    Preset('Melodic', 'C 大调 · 合成音色', '#99a8ff',
           tuple(Pad(note_name(note), (note_voice(note),)) for note in DEFAULT_NOTES)),
    Preset('Chords', 'C 大调 · 常用和弦', '#eb9cd1', tuple(
        Pad(name, tuple(note_voice(note) for note in notes)) for name, notes in CHORDS
    )),
)


def velocity_gain(velocity, voice_count):
    return (0.18 + 0.55 * (velocity / 127) ** 1.7) / voice_count ** 0.65


def _aligned_attack(pcm):
    # The bundled drum WAVs have a few milliseconds of near-silence before the
    # transient. Keep 1 ms before it to preserve the attack and a clean edge.
    samples = array('h')
    samples.frombytes(pcm)
    threshold = max(1, max((abs(sample) for sample in samples), default=0) * .01)
    onset = next((i for i, sample in enumerate(samples[:round(SAMPLE_RATE * .025)])
                  if abs(sample) >= threshold), 0)
    first = max(0, onset - round(SAMPLE_RATE * .001))
    if first == 0:
        return pcm
    return pcm[first * samples.itemsize:]


class PadMixer:
    def __init__(self, device_name=None, *, low_latency=True):
        import pygame
        self.raw_output = None
        self.mixer = pygame.mixer
        self.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=1, buffer=256,
                        devicename=device_name, allowedchanges=0)
        self.mixer.set_num_channels(65)
        self.channels = {
            'live': tuple(self.mixer.Channel(i) for i in range(32)),
            'loop': tuple(self.mixer.Channel(i) for i in range(32, 48)),
            'preview': tuple(self.mixer.Channel(i) for i in range(49, 65)),
        }
        self.click_channel = self.mixer.Channel(48)
        self.next_channel = dict.fromkeys(self.channels, 0)
        self.pedal_channels = set()
        self.release_deadlines = {}
        samples = Path(__file__).with_name('pad_samples')
        voices = {voice for preset in PRESETS for pad in preset.pads for voice in pad.voices}
        self.sounds = {}
        self.prepare_note_voices(int(voice.split('-')[1]) for voice in voices if voice.startswith('note-'))
        for voice in sorted(voices - self.sounds.keys()):
            sound = self.mixer.Sound(str(samples / f'{voice}.wav'))
            pcm = sound.get_raw()
            aligned = _aligned_attack(pcm)
            self.sounds[voice] = sound if aligned is pcm else self.mixer.Sound(buffer=aligned)
        self.click = self.mixer.Sound(buffer=pcm_for_note(81, .032, .55, decay=65))
        self.accent_click = self.mixer.Sound(buffer=pcm_for_note(88, .039, .62, decay=55))

        if (low_latency and sys.platform == 'win32' and 'SDL_AUDIODRIVER' not in os.environ
                and os.getenv('MIDI16_AUDIO_BACKEND') != 'sdl'):
            from pad_wasapi import RawOutput

            try:
                output = RawOutput(device_name)
            except OSError:
                return
            for sound in (*self.sounds.values(), self.click, self.accent_click):
                output.prepare(sound)
            self.raw_output = output

    @property
    def raw_active(self):
        return self.raw_output is not None and self.raw_output.available

    def prepare_note_voices(self, pitches):
        self.prepare_voices(note_voice(pitch) for pitch in pitches)

    def prepare_voices(self, voices):
        for voice in sorted(set(voices) - self.sounds.keys()):
            if voice in NOTE_PITCHES:
                pcm = pcm_for_note(NOTE_PITCHES[voice], .48, .65)
            elif voice in SUSTAIN_PITCHES:
                pcm = pcm_for_note(SUSTAIN_PITCHES[voice], SUSTAIN_SECONDS, .65, decay=1.7)
            else:
                continue
            self.sounds[voice] = self.sound_from_pcm(pcm)

    def _prepare_sound(self, sound):
        if self.raw_active:
            self.raw_output.prepare(sound)
        return sound

    def sound_from_pcm(self, pcm):
        return self._prepare_sound(self.mixer.Sound(buffer=pcm))

    def decode_sample(self, path):
        import pygame

        try:
            return self._prepare_sound(self.mixer.Sound(str(path)))
        except (OSError, pygame.error) as exc:
            raise ValueError('读取音频失败，请检查文件格式和内容') from exc

    def play(self, voices, velocity, bus='live', duration=None):
        if not voices:
            return
        volume = velocity_gain(velocity, len(voices))
        if self.raw_active:
            sounds = tuple((self.sounds[voice], voice in SUSTAIN_PITCHES)
                           for voice in voices if voice in self.sounds)
            if sounds:
                self.raw_output.play(sounds, volume, bus, duration)
            return
        channels = self.channels[bus]
        for voice in voices:
            sound = self.sounds.get(voice)
            if sound is None:
                continue
            start = self.next_channel[bus]
            index = next((i for i in range(len(channels))
                          if not channels[(start + i) % len(channels)].get_busy()), 0)
            index = (index + start) % len(channels)
            channel = channels[index]
            marker = (bus, index)
            self.release_deadlines.pop(marker, None)
            if bus == 'live':
                self.pedal_channels.discard(index)
                if voice in SUSTAIN_PITCHES:
                    self.pedal_channels.add(index)
            channel.play(sound)
            channel.set_volume(volume)
            if duration is not None and voice in SUSTAIN_PITCHES:
                self.release_deadlines[marker] = perf_counter() + duration
            self.next_channel[bus] = (index + 1) % len(channels)

    def advance_releases(self, now):
        due = tuple(marker for marker, deadline in self.release_deadlines.items() if deadline <= now)
        for bus, index in due:
            self.channels[bus][index].fadeout(round(PEDAL_RELEASE_SECONDS * 1000))
            del self.release_deadlines[bus, index]

    def release_pedal(self):
        if self.raw_active:
            self.raw_output.pedal_up()
        for index in self.pedal_channels:
            self.channels['live'][index].fadeout(round(PEDAL_RELEASE_SECONDS * 1000))
        self.pedal_channels.clear()

    def metronome(self, accent=False):
        sound = self.accent_click if accent else self.click
        gain = .45 if accent else .34
        if self.raw_active:
            self.raw_output.play(((sound, False),), gain, 'click')
        else:
            self.click_channel.play(sound)
            self.click_channel.set_volume(gain)

    def pause_loop(self):
        self.stop_bus('loop')
        if self.raw_active:
            self.raw_output.stop('click')
        self.click_channel.stop()

    def stop_bus(self, bus):
        if self.raw_active:
            self.raw_output.stop(bus)
        for channel in self.channels[bus]:
            channel.stop()
        for marker in tuple(key for key in self.release_deadlines if key[0] == bus):
            del self.release_deadlines[marker]
        if bus == 'live':
            self.pedal_channels.clear()

    def close(self):
        if self.raw_output is not None:
            self.raw_output.close()
        self.mixer.quit()
