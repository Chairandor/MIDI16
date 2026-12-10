"""Thread-safe session shared by the physical Pad, editor and Tk."""
from collections import deque
from dataclasses import dataclass, field, replace
from math import floor
import threading
import time

from music_core import note_name
from pad_arrange import Draft, History, Project, Strike, Take, draft_hits, import_track, project_hits, project_voices
from pad_audio import (PEDAL_VOICE, PRESETS, SUSTAIN_PITCHES, SUSTAIN_SECONDS,
                       Preset, note_voice, sustained_voices)
from pad_loop import BEATS_PER_BAR, MAX_BARS, Playback
from pad_presets import PresetBank, USER_COLOR


QUANTIZE_DIVISIONS = 4  # Four grid positions per quarter-note beat.


def _project_range_hits(project, first, limit, begin, end, repeat):
    if not repeat:
        return project_hits(project, begin, min(end, limit))
    span = limit - first
    first_cycle = max(0, floor((begin - first) / span))
    last_cycle = floor((end - first) / span)
    return tuple(hit for cycle in range(first_cycle, last_cycle + 1)
                 for hit in project_hits(project, max(first, begin - cycle * span),
                                         min(limit, end - cycle * span)))


@dataclass
class Capture:
    number: int
    start: int
    bars: int
    quantize: bool
    hits: list[Strike] = field(default_factory=list)
    pedal_hits: dict[int, float] = field(default_factory=dict)


@dataclass(frozen=True)
class PreviewState:
    preset: int
    draft: Draft
    unplaced: Draft
    playing: bool
    beat: float
    section: int
    bars: int | None
    bpm: int
    captured: tuple[Strike, ...]
    recording: bool
    counting_in: bool
    undo: bool
    redo: bool
    lit: tuple[int, ...]
    last_strike: tuple[int, int] | None
    sustain: bool


class Performance:
    def __init__(self, audio, bank=None):
        self.audio = audio
        self.bank = bank if bank is not None else PresetBank()
        self.guide_presets = ()
        self.presets = PRESETS + self.bank.custom
        self.sustain = False
        self._prepare_layouts(self.bank.custom)
        self.unavailable_sounds = set()
        for voice in self.bank.samples:
            try:
                self.audio.sounds[voice] = self.audio.decode_sample(self.bank.sample_path(voice))
            except ValueError:
                self.unavailable_sounds.add(voice)
        self.draft = History(Draft())
        self.project = History(Project())
        self.playback = Playback()
        self.section = 0
        self.segment_bars = self.bank.preferred_segment_bars()
        self.capture = None
        self.context = 'studio'
        self.playback_source = None
        self.project_range = (0, 1, False)
        self.preset = 0
        self.metronome = False
        self.quantize = False
        self.held = [(0.0, 0)] * 16
        self.last_strike = None
        self.preview = deque()
        self.lock = threading.Lock()
        self.quit = threading.Event()
        self.worker = threading.Thread(target=self._run, name='studio-audio', daemon=True)
        self.worker.start()

    def _run(self):
        while not self.quit.wait(0.003):
            with self.lock:
                self._advance(time.perf_counter())

    def _play_hit(self, hit, bus):
        if hit.duration is None:
            self.audio.play(hit.voices, hit.velocity, bus=bus)
        else:
            self.audio.play(hit.voices, hit.velocity, bus=bus, duration=hit.duration)

    def _advance(self, now):
        self.audio.advance_releases(now)
        tick = self._counting_in(now) or (self.metronome and self.playback_source != 'project')
        due, click = self.playback.advance(now, tick)
        for hit in due:
            self._play_hit(hit, 'loop')
        if click:
            beat = floor(self.playback.beat_at(now))
            self.audio.metronome(accent=beat % BEATS_PER_BAR == 0)
        if self.capture and not self.playback.playing:
            self._finish_recording(now)
        while self.preview and self.preview[0][0] <= now:
            scheduled, hit = self.preview.popleft()
            if now - scheduled < 0.1:
                self._play_hit(hit, 'preview')

    def _stop_transport(self, now):
        self.playback.pause(now)
        self.playback_source = None
        self.audio.pause_loop()

    def change_view(self, view):
        with self.lock:
            if view != self.context:
                now = time.perf_counter()
                self._advance(now)
                if self.capture:
                    self._finish_recording(now)
                self._stop_transport(now)
                self.context = view

    def _unplaced(self):
        draft = self.draft.value
        placed = set(self.project.value.imported_takes)
        takes = tuple(take for take in draft.takes if take.token not in placed)
        pending = bool(takes and draft.pending and takes[-1] is draft.takes[-1])
        return Draft(takes, pending)

    def _play_draft(self, now, repeat=False, count_in=False):
        if self.segment_bars is None:
            return
        first = self.section * self.segment_bars * BEATS_PER_BAR
        limit = first + self.segment_bars * BEATS_PER_BAR
        project, draft = self.project.value, self._unplaced()
        self.audio.pause_loop()
        self.playback.change_bpm(project.bpm, now)
        cycles = Draft(tuple(take for take in draft.takes if take.repeat))
        singles = Draft(tuple(take for take in draft.takes if not take.repeat))

        def events(begin, end):
            if end <= first:
                return ()
            begin = max(begin, first)
            if repeat:
                draft_events = draft_hits(cycles, begin, end) + draft_hits(singles, begin, min(end, limit))
            else:
                draft_events = draft_hits(draft, begin, min(end, limit))
            backing = _project_range_hits(project, first, limit, begin, end, repeat)
            return (*draft_events, *backing)

        start = first - BEATS_PER_BAR if count_in else first
        self.playback.start(now, start, limit, (), repeat=repeat, stream=events)
        self.playback_source = 'draft'

    def _toggle_draft(self, now):
        if self.capture:
            return
        if self.playback_source == 'draft':
            if self.playback.playing:
                self.playback.pause(now)
                self.audio.pause_loop()
            else:
                self.playback.resume(now)
        else:
            draft = self._unplaced()
            latest = draft.takes[-1] if draft.pending else None
            repeat = bool(latest and latest.repeat and self.segment_bars and latest.start // self.segment_bars == self.section)
            self._play_draft(now, repeat=repeat)

    def _start_recording(self, now):
        if self.segment_bars is None:
            return
        number = len(self.draft.value.takes) + 1
        self.capture = Capture(number, self.section * self.segment_bars, self.segment_bars,
                               quantize=self.quantize)
        self._play_draft(now, count_in=True)
        self._advance(now)

    def _counting_in(self, now):
        return (self.capture is not None and
                self.playback.beat_at(now) < self.capture.start * BEATS_PER_BAR)

    def _finish_recording(self, now):
        cancelled = self._counting_in(now)
        capture, self.capture = self.capture, None
        self._stop_transport(now)
        if cancelled:
            return
        base = self.draft.value.confirm()
        if capture.hits:
            self._settle_pedal_notes(capture, now)
            hits = sorted(capture.hits, key=lambda hit: hit.beat)
            if capture.quantize:
                divisions = QUANTIZE_DIVISIONS
                # The end of the take belongs to the next segment.
                last = capture.bars * BEATS_PER_BAR * divisions - 1
                hits = [replace(hit, beat=min(last, floor(hit.beat * divisions + .5)) / divisions)
                        for hit in hits]
            take = Take(capture.number, capture.start, capture.bars, tuple(hits))
            base = base.append(take)
        self.draft.commit(base)

    def _cycle_latest(self, now):
        if self.capture or self.segment_bars is None or not self._unplaced().pending:
            return
        self.draft.commit(self.draft.value.toggle_latest())
        latest = self.draft.value.takes[-1]
        self.section = latest.start // self.segment_bars
        self._play_draft(now, repeat=latest.repeat)

    @staticmethod
    def _settle_pedal_notes(capture, now):
        for index, start in capture.pedal_hits.items():
            length = min(SUSTAIN_SECONDS, max(.01, now - start))
            capture.hits[index] = replace(capture.hits[index], duration=length)
        capture.pedal_hits.clear()

    def _release_pedal(self, now):
        if not self.sustain:
            return
        self.sustain = False
        self.audio.release_pedal()
        if self.capture:
            self._settle_pedal_notes(self.capture, now)

    def strike(self, pad, velocity):
        now = time.perf_counter()
        with self.lock:
            note = self.presets[self.preset].pads[pad]
            self.held[pad] = (now, velocity)
            self.last_strike = (pad, velocity)
            if note.voices == (PEDAL_VOICE,):
                if self.sustain:
                    self._release_pedal(now)
                else:
                    self.sustain = True
                return
            voices = sustained_voices(note.voices) if self.sustain else note.voices
            self.audio.play(voices, velocity)
            if self.capture:
                capture = self.capture
                beat = self.playback.beat_at(now) - capture.start * BEATS_PER_BAR
                if 0 <= beat < capture.bars * BEATS_PER_BAR:
                    if voices != note.voices:
                        capture.pedal_hits[len(capture.hits)] = now
                    capture.hits.append(Strike(beat, note.label, voices, velocity, capture.number))

    def control(self, key):
        with self.lock:
            now = time.perf_counter()
            self._advance(now)
            if key == 0:
                self._select_preset((self.preset + 1) % len(self.presets), now)
                return
            if self.context == 'project':
                if key == 1:
                    start, end, repeat = self.project_range
                    if not repeat:
                        start, end = 0, self.project.value.end_bar
                    self._toggle_project(now, start, end, repeat)
                return
            if self.context != 'studio':
                return
            if key == 1:
                self._toggle_draft(now)
            elif key == 2:
                if self.capture:
                    self._finish_recording(now)
                else:
                    self._start_recording(now)
            elif key == 3:
                self._cycle_latest(now)

    def reset_loop(self):
        with self.lock:
            self.capture = None
            self._stop_transport(time.perf_counter())
            self.draft.commit(Draft())

    def edit_draft_history(self, redo=False):
        with self.lock:
            if self.capture:
                return
            operation = self.draft.redo if redo else self.draft.undo
            if operation():
                self._stop_transport(time.perf_counter())

    def set_section(self, section, bars=None):
        if type(section) is not int or section < 0:
            raise ValueError('段号从 1 开始')
        if bars is not None and (type(bars) is not int or not 1 <= bars <= MAX_BARS):
            raise ValueError(f'段长须在 1–{MAX_BARS} 小节之间')
        with self.lock:
            if self.capture:
                raise ValueError('结束录制后再调整段号或段长')
            new_length = bars is not None and bars != self.segment_bars
            if section != self.section or new_length:
                self.section = section
                if new_length:
                    self.segment_bars = bars
                self._stop_transport(time.perf_counter())
        if new_length:
            self.bank.save_segment_bars(bars)

    def _prepare_layouts(self, layouts):
        voices = {voice for layout in layouts for pad in layout.pads for voice in pad.voices}
        if PEDAL_VOICE in voices:
            voices.update(sustained_voices(tuple(voices)))
        self.audio.prepare_voices(voices)

    def _select_preset(self, preset, now):
        if self.preset != preset:
            self._release_pedal(now)
            self.preset = preset

    def _set_guides(self, layouts):
        self.guide_presets = tuple(dict.fromkeys(layouts))
        self.presets = PRESETS + self.bank.custom + self.guide_presets

    def clear_teaching_presets(self):
        with self.lock:
            if self.preset >= len(PRESETS) + len(self.bank.custom):
                self._select_preset(2, time.perf_counter())
            self._set_guides(())

    def apply_teaching_step(self, step, bpm=None, layouts=None):
        if layouts is not None:
            self._prepare_layouts(layouts)
        with self.lock:
            if self.capture:
                raise ValueError('结束本轮录制后再切换教学步骤')
            now = time.perf_counter()
            self._stop_transport(now)
            if layouts is not None:
                # Old lesson layouts can be discarded after releasing their notes.
                self._release_pedal(now)
                self._set_guides(layouts)
            mapping = self.presets.index(step.layout) if step.layout else step.preset
            self._select_preset(mapping, now)
            self.section, self.segment_bars = step.section, step.bars
            project = self.project.value
            if bpm is not None and not project.tracks and not self.draft.value.takes:
                self.project.commit(replace(project, bpm=bpm))
            self.preview.clear()
            self.audio.stop_bus('preview')

    def set_bpm(self, bpm):
        if not 40 <= bpm <= 200:
            raise ValueError('BPM 须在 40–200 之间')
        with self.lock:
            if self.capture:
                raise ValueError('结束录制后再调整 BPM')
            now = time.perf_counter()
            self._advance(now)
            self.project.commit(replace(self.project.value, bpm=bpm))
            if self.playback_source == 'draft':
                self.playback.change_bpm(bpm, now)

    def set_metronome(self, enabled):
        with self.lock:
            self.metronome = enabled

    def set_quantize(self, enabled):
        with self.lock:
            self.quantize = enabled

    def snapshot(self):
        with self.lock:
            now = time.perf_counter()
            capture = self.capture
            first = self.section * (self.segment_bars or 0) * BEATS_PER_BAR
            beat = self.playback.beat_at(now) if self.playback_source == 'draft' else first
            hits = tuple(replace(hit, beat=hit.beat + capture.start * BEATS_PER_BAR)
                         for hit in capture.hits) if capture else ()
            return PreviewState(self.preset, self.draft.value, self._unplaced(),
                                self.playback_source == 'draft' and self.playback.playing, beat,
                                self.section, self.segment_bars, self.project.value.bpm, hits, bool(capture),
                                self._counting_in(now), bool(self.draft.undo_stack), bool(self.draft.redo_stack),
                                tuple(v if now - t < 0.17 else 0 for t, v in self.held), self.last_strike, self.sustain)

    @staticmethod
    def _score_hits(score, batch=0):
        return tuple(Strike(event['beat'], note_name(event['note']),
                            (note_voice(event['note']),), event['velocity'], batch)
                     for event in score['events'])

    def _queue_preview(self, hits, bpm):
        with self.lock:
            self.audio.stop_bus('preview')
            start = time.perf_counter()
            self.preview = deque((start + hit.beat * 60 / bpm, hit) for hit in hits)

    def play_preview(self, score):
        self.audio.prepare_note_voices(event['note'] for event in score['events'])
        self._queue_preview(self._score_hits(score), score['bpm'])

    def play_drum_preview(self, plan):
        first = (plan.window.first_bar - 1) * BEATS_PER_BAR
        if plan.melody:
            self.audio.prepare_note_voices(note.pitch for note in plan.melody)
        hits = [Strike(note.beat - first, note_name(note.pitch), (note_voice(note.pitch),), note.velocity, 0)
                for note in plan.melody]
        for step in plan.teaching.steps[:len(plan.rounds)]:
            for cue in step.cues:
                pad = PRESETS[step.preset].pads[cue.pad]
                hits.append(Strike(cue.beat - first, pad.label, pad.voices, cue.velocity, 0))
        self._queue_preview(sorted(hits, key=lambda hit: hit.beat), plan.bpm)

    def stop_preview(self):
        with self.lock:
            self.preview.clear()
            self.audio.stop_bus('preview')

    def append_score(self, score):
        self.audio.prepare_note_voices(event['note'] for event in score['events'])
        with self.lock:
            if self.capture:
                raise ValueError('结束录制后再加入乐谱')
            if self.segment_bars is None:
                raise ValueError('请先在演奏台选择段长')
            number = len(self.draft.value.takes) + 1
            take = Take(number, self.section * self.segment_bars, score['bars'], self._score_hits(score, number))
            self.draft.commit(self.draft.value.append(take))
            self._stop_transport(time.perf_counter())
            self.preview.clear()
            self.audio.stop_bus('preview')

    def add_track(self, start, repeats):
        with self.lock:
            if self.capture:
                raise ValueError('结束录制后再导入')
            old = self.project.value
            used = {track.name for track in old.tracks}
            number = len(old.tracks) + 1
            while f'轨道 {number}' in used:
                number += 1
            draft = self._unplaced()
            track = import_track(draft, f'轨道 {number}', start, repeats)
            tokens = tuple(take.token for take in draft.takes if take.hits)
            self.project.commit(replace(old, tracks=(*old.tracks, track), imported_takes=(*old.imported_takes, *tokens)))
            self.draft.commit(self.draft.value.confirm())
            self._stop_transport(time.perf_counter())
            return len(old.tracks)

    def project_snapshot(self):
        with self.lock:
            now = time.perf_counter()
            current = self.playback_source == 'project'
            return (self.project.value, bool(self.project.undo_stack), bool(self.project.redo_stack),
                    current and self.playback.playing, self.playback.beat_at(now) if current else 0)

    def edit_project(self, edit):
        with self.lock:
            if self.project.commit(edit(self.project.value)):
                self._stop_transport(time.perf_counter())

    def edit_project_history(self, redo=False):
        with self.lock:
            operation = self.project.redo if redo else self.project.undo
            if operation():
                self._stop_transport(time.perf_counter())

    def project_audio(self, project):
        voices = project_voices(project)
        self.audio.prepare_voices(voices)
        with self.lock:
            missing = voices - self.audio.sounds.keys()
            if missing:
                raise ValueError('作品有缺失的音色，请恢复采样后重试')
            sounds = {voice: self.audio.sounds[voice] for voice in voices}
        return {voice: sound.get_raw() for voice, sound in sounds.items()}

    def load_project(self, project, samples):
        self.audio.prepare_voices(project_voices(project))
        sounds = {voice: self.audio.sound_from_pcm(pcm) for voice, pcm in samples.items()}
        with self.lock:
            self._stop_transport(time.perf_counter())
            self.audio.sounds.update(sounds)
            self.project = History(project)
            self.project_range = (0, project.end_bar, False)

    def _toggle_project(self, now, start, end, repeat, restart=False):
        project = self.project.value
        if not project.tracks or end <= start:
            return
        configured = self.playback_source == 'project' and self.project_range == (start, end, repeat)
        if configured and not restart:
            if self.playback.playing:
                self.playback.pause(now)
                self.audio.pause_loop()
            else:
                self.playback.resume(now)
            return
        self.audio.pause_loop()
        self.playback.change_bpm(project.bpm, now)
        first, limit = start * BEATS_PER_BAR, end * BEATS_PER_BAR
        def events(begin, end):
            return _project_range_hits(project, first, limit, begin, end, repeat)

        self.playback.start(now, first, limit, (), repeat, stream=events)
        self.playback_source = 'project'
        self.project_range = (start, end, repeat)

    def play_project(self, start, end, repeat=False, restart=False):
        with self.lock:
            now = time.perf_counter()
            self._advance(now)
            self._toggle_project(now, start, end, repeat, restart)

    def select(self, preset):
        with self.lock:
            self._select_preset(preset, time.perf_counter())

    def is_custom_preset(self, index):
        return len(PRESETS) <= index < len(PRESETS) + len(self.bank.custom)

    def save_preset(self, base_index, name=None, pad_index=None, pad=None, sample=None, sound=None):
        base = self.presets[base_index]
        if name is None and not self.is_custom_preset(base_index):
            raise ValueError('请将该布局另存为自定义预设')
        pads = list(base.pads)
        if pad_index is not None:
            pads[pad_index] = pad
        preset = Preset(name if name is not None else base.name, '自定义', USER_COLOR, tuple(pads))
        self._prepare_layouts((preset,))
        index = None if name is not None else base_index - len(PRESETS)
        custom_index = self.bank.save_preset(preset, index=index, sample=sample)
        with self.lock:
            if sample is not None:
                voice = sample.voice
                self.audio.sounds[voice] = sound
                self.unavailable_sounds.discard(voice)
            self._release_pedal(time.perf_counter())
            self._set_guides(self.guide_presets)
            self.preset = len(PRESETS) + custom_index

    def close(self):
        self.quit.set()
        self.worker.join()
        self.audio.close()
