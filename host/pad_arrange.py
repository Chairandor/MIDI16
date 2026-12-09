"""Immutable takes, clips and track edits shared by the preview and project."""
from dataclasses import dataclass, field, replace
from math import floor
from typing import Generic, TypeVar
from uuid import uuid4

from pad_loop import BEATS_PER_BAR


T = TypeVar('T')


class History(Generic[T]):
    def __init__(self, value: T):
        self.value = value
        self.undo_stack: list[T] = []
        self.redo_stack: list[T] = []

    def commit(self, value: T):
        if value == self.value:
            return False
        self.undo_stack.append(self.value)
        self.value = value
        self.redo_stack.clear()
        return True

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.value)
            self.value = self.undo_stack.pop()
            return True
        return False

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.value)
            self.value = self.redo_stack.pop()
            return True
        return False


@dataclass(frozen=True)
class Strike:
    beat: float
    label: str
    voices: tuple[str, ...]
    velocity: int
    batch: int
    duration: float | None = None


@dataclass(frozen=True)
class Take:
    number: int
    start: int          # zero-based measure
    bars: int
    hits: tuple[Strike, ...]
    repeat: bool = False
    token: str = field(default_factory=lambda: uuid4().hex, compare=False, repr=False)

    @property
    def first(self):
        return self.start * BEATS_PER_BAR

    @property
    def period(self):
        return self.bars * BEATS_PER_BAR

    @property
    def end(self):
        return self.first + self.period


@dataclass(frozen=True)
class Draft:
    takes: tuple[Take, ...] = ()
    pending: bool = False

    def confirm(self):
        return replace(self, pending=False)

    def toggle_latest(self):
        if not self.pending:
            return self
        latest = self.takes[-1]
        return replace(self, takes=(*self.takes[:-1], replace(latest, repeat=not latest.repeat)))

    def append(self, take):
        return Draft((*self.takes, take), pending=True)

    @property
    def end_bar(self):
        return max((take.start + take.bars for take in self.takes), default=1)


@dataclass(frozen=True)
class Batch:
    number: int
    first: int
    bars: int
    repeat: bool


@dataclass(frozen=True)
class LoopPart:
    number: int
    start: int
    bars: int
    repeats: int
    hits: tuple[Strike, ...]
    limit: int | None = None

    @property
    def end(self):
        end = self.start + self.bars * self.repeats
        return min(end, self.limit) if self.limit is not None else end


@dataclass(frozen=True)
class Clip:
    start: int
    bars: int
    hits: tuple[Strike, ...]
    batches: tuple[Batch, ...]
    loops: tuple[LoopPart, ...] = ()
    single_bars: int = 0

    @property
    def end(self):
        return self.start + self.bars


@dataclass(frozen=True)
class Track:
    name: str
    clips: tuple[Clip, ...]


@dataclass(frozen=True)
class Project:
    bpm: int = 100
    tracks: tuple[Track, ...] = ()
    imported_takes: tuple[str, ...] = ()

    @property
    def end_bar(self):
        return max((clip.end for track in self.tracks for clip in track.clips), default=1)


def take_hits(take, first, end):
    """Yield absolute hits in [first, end), including repetitions after their origin."""
    if end <= take.first or not take.hits:
        return
    begin = max(0, floor((first - take.first) / take.period)) if take.repeat else 0
    cycles = floor((end - take.first) / take.period) + 1 if take.repeat else 1
    for cycle in range(begin, cycles):
        offset = take.first + take.period * cycle
        for hit in take.hits:
            beat = offset + hit.beat
            if first <= beat < end:
                yield replace(hit, beat=beat)


def draft_hits(draft, first, end):
    return tuple(sorted((hit for take in draft.takes for hit in take_hits(take, first, end)),
                        key=lambda hit: hit.beat))


def import_track(draft, name, start, repeats):
    if not name.strip():
        raise ValueError('请输入轨道名称')
    if type(start) is not int or start < 0 or type(repeats) is not int or repeats < 1:
        raise ValueError('起始小节和循环次数须为正整数')
    takes = tuple(take for take in draft.takes if take.hits)
    if not takes:
        raise ValueError('没有录制可导入')
    origin = min(take.start for take in takes)
    hits, batches, loops = [], [], []
    single_bars = 0
    for take in takes:
        relative = take.start - origin
        batches.append(Batch(take.number, take.start, take.bars, take.repeat))
        if take.repeat:
            loops.append(LoopPart(take.number, relative, take.bars, repeats, take.hits))
        else:
            single_bars = max(single_bars, relative + take.bars)
            hits.extend(replace(hit, beat=hit.beat + relative * BEATS_PER_BAR) for hit in take.hits)
    length = max(1, single_bars, *(loop.end for loop in loops))
    clip = Clip(start, length, tuple(sorted(hits, key=lambda hit: hit.beat)), tuple(batches),
                tuple(loops), single_bars)
    return Track(name.strip(), (clip,))


def clip_hits(clip, first=0, end=None):
    """Expand repeats for display/play/render. Source notes stay independent."""
    finish = clip.bars * BEATS_PER_BAR
    end = finish if end is None else min(end, finish)
    first = max(0, first)
    if end <= first:
        return
    for hit in clip.hits:
        if first <= hit.beat < end:
            yield hit
    for loop in clip.loops:
        start = loop.start * BEATS_PER_BAR
        limit = min(end, loop.end * BEATS_PER_BAR)
        period = loop.bars * BEATS_PER_BAR
        if limit <= max(first, start) or not loop.hits:
            continue
        cycle_first = max(0, floor((first - start) / period))
        cycle_end = min(loop.repeats, floor((limit - start) / period) + 1)
        for cycle in range(cycle_first, cycle_end):
            base = start + cycle * period
            for hit in loop.hits:
                if first <= base + hit.beat < limit:
                    yield replace(hit, beat=base + hit.beat)


def project_hits(project, first=0, end=None):
    output = []
    for track in project.tracks:
        for clip in track.clips:
            base = clip.start * BEATS_PER_BAR
            limit = None if end is None else end - base
            output.extend(replace(hit, beat=hit.beat + base)
                          for hit in clip_hits(clip, first - base, limit))
    return tuple(sorted(output, key=lambda hit: hit.beat))


def project_voices(project):
    return {voice for track in project.tracks for clip in track.clips
            for notes in (clip.hits, *(loop.hits for loop in clip.loops))
            for hit in notes for voice in hit.voices}


def replace_track(project, index, track):
    tracks = list(project.tracks)
    if track is None:
        del tracks[index]
    else:
        tracks[index] = track
    return replace(project, tracks=tuple(tracks))


def update_clips(project, changes, additions=()):
    # Validate the resulting arrangement after a whole group moves together.
    by_track = {index for index, _ in changes} | {index for index, _ in additions}
    tracks = list(project.tracks)
    for index in by_track:
        track = tracks[index]
        clips = [changes.get((index, ci), clip) for ci, clip in enumerate(track.clips)]
        clips = [clip for clip in clips if clip is not None]
        clips.extend(clip for ti, clip in additions if ti == index)
        ordered = sorted(clips, key=lambda clip: clip.start)
        if any(clip.start < 0 or clip.bars < 1 for clip in ordered):
            raise ValueError('片段起点须在第 1 小节之后（含第 1 小节）')
        if any(left.end > right.start for left, right in zip(ordered, ordered[1:])):
            raise ValueError('同一轨道上的片段不能重叠')
        tracks[index] = replace(track, clips=tuple(clips))
    return replace(project, tracks=tuple(tracks))


def replace_clip(project, track_index, clip_index, clip):
    if clip_index is None:
        return update_clips(project, {}, ((track_index, clip),))
    return update_clips(project, {(track_index, clip_index): clip})


def trim_clip(clip, first_bar, end_bar):
    if not 0 <= first_bar < end_bar <= clip.bars:
        raise ValueError('请检查要保留的片段小节范围')
    offset = first_bar * BEATS_PER_BAR
    limit = end_bar * BEATS_PER_BAR
    hits = tuple(replace(hit, beat=hit.beat - offset)
                 for hit in clip.hits if offset <= hit.beat < limit)
    loops = []
    for loop in clip.loops:
        visible_end = min(end_bar, loop.end)
        if visible_end <= max(first_bar, loop.start):
            continue
        discarded = max(0, (first_bar - loop.start) // loop.bars)
        start = loop.start + discarded * loop.bars - first_bar
        count = min(loop.repeats - discarded, (visible_end - first_bar - start + loop.bars - 1) // loop.bars)
        cutoff = visible_end - first_bar
        bound = cutoff if cutoff < start + count * loop.bars else None
        loops.append(replace(loop, start=start, repeats=count, limit=bound))
    floor_bars = max(0, min(end_bar, clip.single_bars) - first_bar)
    return replace(clip, start=clip.start + first_bar, bars=end_bar - first_bar,
                   hits=hits, loops=tuple(loops), single_bars=floor_bars)


def change_repeats(clip, loop_index, repeats):
    if type(repeats) is not int or repeats < 1:
        raise ValueError('循环次数须为正整数')
    loops = list(clip.loops)
    current = loops[loop_index]
    if current.repeats == repeats:
        return clip
    loops[loop_index] = replace(current, repeats=repeats, limit=None)
    if loops[loop_index].end <= 0:
        raise ValueError('该次数超出裁剪后可播放的范围')
    single_bars = max(clip.single_bars, *(floor(hit.beat / BEATS_PER_BAR) + 1 for hit in clip.hits), 0)
    before = max(single_bars, *(loop.end for loop in clip.loops))
    preserved_tail = clip.bars if clip.bars > before else 0
    bars = max(1, single_bars, preserved_tail, *(loop.end for loop in loops))
    return replace(clip, bars=bars, loops=tuple(loops))


def edit_strikes(clip, edits, additions=()):
    """References are (loop index, strike index), with -1 for single strikes."""
    sources = (clip.hits, *(loop.hits for loop in clip.loops))
    limits = (clip.bars * BEATS_PER_BAR, *(loop.bars * BEATS_PER_BAR for loop in clip.loops))
    updated = []
    for index, (hits, limit) in enumerate(zip(sources, limits, strict=True), start=-1):
        result = [edits.get((index, offset), note) for offset, note in enumerate(hits)]
        result = [note for note in result if note is not None]
        result.extend(note for target, note in additions if target == index)
        if any(not 0 <= note.beat < limit for note in result):
            raise ValueError('敲击超出所在片段或循环的范围')
        updated.append(tuple(sorted(result, key=lambda note: note.beat)))
    return replace(clip, hits=updated[0],
                   loops=tuple(replace(loop, hits=hits) for loop, hits in zip(clip.loops, updated[1:], strict=True)))
