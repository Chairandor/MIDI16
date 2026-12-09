"""Beat clock shared by the draft preview, recording and the arrangement."""
from bisect import bisect_right
from math import floor, inf, nextafter


BEATS_PER_BAR = 4
MAX_BARS = 16


class Playback:
    def __init__(self, bpm=100):
        self.bpm = bpm
        self.anchor = None
        self.first = 0
        self.end = BEATS_PER_BAR
        self.offset = 0.0
        self.cursor = -1e-7
        self.repeat = False
        self.hits = ()
        self.beats = ()
        self.stream = None

    @property
    def playing(self):
        return self.anchor is not None

    def elapsed(self, now):
        if self.anchor is None:
            return self.offset
        return self.offset + (now - self.anchor) * self.bpm / 60

    @property
    def span(self):
        return self.end - self.first

    def beat_at(self, now):
        elapsed = self.elapsed(now)
        return self.first + (elapsed % self.span if self.repeat else min(self.span, elapsed))

    def start(self, now, first, end, hits, repeat=False, stream=None):
        if end <= first:
            raise ValueError('播放范围必须至少有一拍')
        self.first, self.end = first, end
        self.hits = tuple(hit for hit in hits if first <= hit.beat < end)
        self.beats = tuple(hit.beat - first for hit in self.hits)
        self.repeat = repeat
        self.stream = stream
        self.offset = 0.0
        self.cursor = -1e-7
        self.anchor = now

    def pause(self, now):
        if self.playing:
            self.offset = self.elapsed(now)
            self.anchor = None

    def resume(self, now):
        if not self.playing:
            if not self.repeat and self.offset >= self.span:
                self.offset = 0.0
                self.cursor = -1e-7
            self.anchor = now

    def change_bpm(self, bpm, now):
        if not 40 <= bpm <= 200:
            raise ValueError('BPM 须在 40–200 之间')
        self.offset = self.elapsed(now)
        if self.playing:
            self.anchor = now
        self.bpm = bpm

    def advance(self, now, metronome=False):
        if not self.playing:
            return (), False
        elapsed = self.elapsed(now)
        end = elapsed if self.repeat else min(self.span, elapsed)
        start = max(self.cursor, end - 0.10 * self.bpm / 60)
        self.cursor = end
        first_cycle = max(0, floor(start / self.span)) if self.repeat else 0
        last_cycle = floor(end / self.span) if self.repeat else 0
        due = []
        if self.stream is not None:
            first = nextafter(self.first + start, inf)
            limit = nextafter(self.first + end, inf)
            due = self.stream(first, limit)
        else:
            for cycle in range(first_cycle, last_cycle + 1):
                offset = cycle * self.span
                start_index = bisect_right(self.beats, start - offset)
                end_index = bisect_right(self.beats, end - offset)
                due.extend(self.hits[start_index:end_index])
        click = metronome and floor(end) > floor(start) and (self.repeat or elapsed < self.span)
        if not self.repeat and elapsed >= self.span:
            self.offset = self.span
            self.anchor = None
        return due, click
