"""Eight-beat transport and single-step take history."""
from dataclasses import dataclass
from math import floor


BEATS = 8


@dataclass(frozen=True)
class Hit:
    beat: float
    voices: tuple[str, ...]
    velocity: int


class Loop:
    def __init__(self, bpm=100):
        self.bpm = bpm
        self.reset()

    def reset(self):
        self.anchor = None
        self.position = 0.0
        self.cursor = -1e-7
        self.events = ()
        self.previous = None
        self.redo = None
        self.take_start = None
        self.take = []

    @property
    def playing(self):
        return self.anchor is not None

    def beat_at(self, now):
        if not self.playing:
            return self.position
        return self.position + (now - self.anchor) * self.bpm / 60

    def recording_state(self, now):
        if self.take_start is None:
            return 'idle'
        return 'armed' if self.beat_at(now) < self.take_start else 'recording'

    def toggle_play(self, now):
        if self.playing:
            self.finish_take()
            self.position = self.beat_at(now)
            self.anchor = None
        else:
            self.anchor = now

    def toggle_record(self, now):
        if self.take_start is not None:
            self.finish_take()
            return
        if not self.playing:
            self.position = 0.0
            self.cursor = -1e-7
            self.anchor = now
            self.take_start = 0
        else:
            self.take_start = (floor(self.beat_at(now) / BEATS) + 1) * BEATS

    def hit(self, voices, velocity, now):
        beat = self.beat_at(now)
        if self.take_start is not None and self.take_start <= beat < self.take_start + BEATS:
            self.take.append(Hit(beat - self.take_start, voices, velocity))

    def finish_take(self):
        if self.take:
            self.previous = self.events
            self.redo = None
            self.events = tuple(sorted((*self.events, *self.take), key=lambda hit: hit.beat))
        self.take_start = None
        self.take = []

    def toggle_history(self):
        if self.take_start is not None:
            return None
        if self.redo is not None:
            self.previous, self.events = self.events, self.redo
            self.redo = None
            return 'redo'
        if self.previous is not None:
            self.redo, self.events = self.events, self.previous
            self.previous = None
            return 'undo'
        return None

    def change_bpm(self, bpm, now):
        if not 40 <= bpm <= 200:
            raise ValueError('BPM 须在 40–200 之间')
        if self.take_start is not None:
            raise ValueError('结束录制后再改 BPM')
        self.position = self.beat_at(now)
        if self.playing:
            self.anchor = now
        self.bpm = bpm

    def advance(self, now, metronome=False):
        if not self.playing:
            return [], 0
        end = self.beat_at(now)
        # A delayed worker never dumps an entire stale loop into the mixer.
        start = max(self.cursor, end - 0.10 * self.bpm / 60)
        self.cursor = end
        due = []
        take_end = self.take_start + BEATS if self.take_start is not None else None
        if take_end is not None and end >= take_end:
            due.extend(self._hits_between(start, take_end - 1e-8))
            self.finish_take()
            due.extend(self._hits_between(max(start, take_end - 1e-8), end))
        else:
            due.extend(self._hits_between(start, end))
        clicks = max(0, floor(end) - floor(start)) if metronome else 0
        return due, clicks

    def _hits_between(self, start, end):
        if start >= end:
            return []
        return [
            hit
            for cycle in range(floor(start / BEATS), floor(end / BEATS) + 1)
            for hit in self.events
            if start < cycle * BEATS + hit.beat <= end
        ]
