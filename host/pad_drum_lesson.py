"""Keep MIDI percussion timings and turn selected hits into Pad Studio steps."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from pad_audio import PRESETS
from pad_loop import BEATS_PER_BAR
from pad_teaching import Cue, Step, Teaching, melody_steps
from score_library import lead_priority, midi_bpm_at, read_midi


_PAD_GROUPS = (
    (0, (35, 36)), (1, (37, 38, 40)), (2, (42, 44)), (3, (46,)),
    (6, (41, 43, 45, 64, 66)), (7, (47, 48, 50, 60, 61, 62, 63, 65, 67, 68)),
    (11, (39,)), (12, (49, 52, 55, 57)), (13, (51, 53, 59)),
)
_GM_PAD = {note: pad for pad, notes in _PAD_GROUPS for note in notes}
_MAX_WINDOW_HITS = 320
_MAX_WINDOWS = 8
_PADS = PRESETS[0].pads


@dataclass(frozen=True)
class DrumHit:
    id: int
    tick: int
    note: int
    pad: int
    velocity: int


@dataclass(frozen=True)
class ReferenceNote:
    beat: float
    pitch: int
    velocity: int


@dataclass(frozen=True)
class PitchedPart:
    name: str
    onsets: tuple[ReferenceNote, ...]


@dataclass(frozen=True)
class DrumSong:
    title: str
    ppq: int
    hits: tuple[DrumHit, ...]
    tempos: tuple[tuple[int, int], ...]
    pitched_parts: tuple[PitchedPart, ...]


@dataclass(frozen=True)
class DrumWindow:
    section: int
    bars: int
    hits: tuple[DrumHit, ...]

    @property
    def first_bar(self):
        return self.section * self.bars + 1


@dataclass(frozen=True)
class DrumPlan:
    teaching: Teaching
    window: DrumWindow
    rounds: tuple[tuple[int, ...], ...]
    bpm: int
    method: str
    melody: tuple[ReferenceNote, ...]


def read_drum_song(data, title):
    midi = read_midi(data)
    events, tempos, meters = {}, [], set()
    parts = defaultdict(list)
    count = 0
    for track_index, track in enumerate(midi.tracks):
        tick = 0
        for msg in track:
            count += 1
            if count > 200000:
                raise ValueError('MIDI 事件过多')
            tick += msg.time
            if msg.type == 'time_signature':
                meters.add((msg.numerator, msg.denominator))
            elif msg.type == 'set_tempo':
                tempos.append((tick, msg.tempo))
            elif msg.type == 'note_on' and msg.velocity:
                if msg.channel != 9:
                    parts[track_index, msg.channel].append(
                        ReferenceNote(tick / midi.ticks_per_beat, msg.note, msg.velocity))
                    continue
                pad = _GM_PAD.get(msg.note, 10)
                # Several GM sounds can use the same physical pad. Keep the
                # stronger source hit if two of them land at the same tick.
                previous = events.get((tick, pad))
                if previous is None or msg.velocity > previous[1]:
                    events[tick, pad] = (msg.note, msg.velocity)
    if not events:
        return None
    if meters and not meters.issubset({(4, 4), (2, 4)}):
        raise ValueError('鼓轨教学目前支持 4/4 或合并为四拍的 2/4 MIDI')
    hits = tuple(DrumHit(index, tick, note, pad, velocity)
                 for index, ((tick, pad), (note, velocity)) in enumerate(sorted(events.items()), 1))
    pitched_parts = tuple(PitchedPart(midi.tracks[track_index].name, tuple(notes))
                          for (track_index, _), notes in sorted(parts.items()))
    return DrumSong(title[:65], midi.ticks_per_beat, hits,
                    tuple(sorted(tempos, key=lambda item: item[0])), pitched_parts)


def drum_windows(song, bars, near=1, prior=None):
    span = song.ppq * BEATS_PER_BAR * bars
    groups = {}
    for hit in song.hits:
        groups.setdefault(hit.tick // span, []).append(hit)
    target = (max(1, near) - 1) // bars

    def priority(section):
        return section != prior, abs(section-target), section

    covered = sorted(groups, key=priority)[:_MAX_WINDOWS]
    return tuple(DrumWindow(section, bars, tuple(groups[section][: _MAX_WINDOW_HITS]))
                 for section in sorted(covered))


def requested_section(text):
    match = re.search(r'第?\s*(\d{1,4})\s*(?:[-–—~～至到]\s*第?\s*\d{1,4}\s*)?小节', text)
    return int(match[1]) if match and int(match[1]) else None


def _tempo(song, window):
    # Some files set their real tempo after setup messages and before the first hit.
    return min(200, max(40, midi_bpm_at(song.tempos, window.hits[0].tick)))


def _names(hits):
    return '、'.join(_PADS[pad].label for pad in sorted({hit.pad for hit in hits}))


def _window_melody(song, window):
    first = (window.first_bar - 1) * BEATS_PER_BAR
    end = first + window.bars * BEATS_PER_BAR
    candidates = ((part.name, tuple(note for note in part.onsets if first <= note.beat < end))
                  for part in song.pitched_parts)
    _, chosen = max(((name, notes) for name, notes in candidates if notes),
                    key=lambda part: lead_priority(part[0], [note.pitch for note in part[1]]),
                    default=('', ()))
    return chosen


def _build(song, window, batches, method):
    steps = tuple(Step(f'鼓组 · {_names(hits)}', window.section, window.bars, 0,
                       tuple(Cue(hit.tick/song.ppq, hit.pad, hit.velocity)
                             for hit in sorted(hits, key=lambda hit: (hit.tick, hit.pad))))
                  for hits in batches)
    melody = _window_melody(song, window)
    guide = melody_steps(tuple((note.beat, note.pitch, note.velocity) for note in melody),
                         window.section, window.bars)
    return DrumPlan(Teaching(song.title, (*steps, *guide)), window,
                    tuple(tuple(hit.id for hit in hits) for hits in batches), _tempo(song, window),
                    method, melody)


def _thin(hits, ppq, simple):
    # Preserve original ticks. Thin the densest same-pad runs, keeping the
    # stronger hit when adjacent hits compete for the same space.
    gap = ppq * (.45 if simple else .12)
    by_pad = {}
    for hit in hits:
        bucket = by_pad.setdefault(hit.pad, [])
        if bucket and hit.tick - bucket[-1].tick < gap:
            if hit.velocity > bucket[-1].velocity:
                bucket[-1] = hit
        else:
            bucket.append(hit)
    by_tick = {}
    for bucket in by_pad.values():
        for hit in bucket:
            by_tick.setdefault(hit.tick, []).append(hit)
    return tuple(hit for _, event in sorted(by_tick.items())
                 for hit in sorted(event, key=lambda hit: (-hit.velocity, hit.pad))[:2])


def local_drum_plan(song, windows, target=1, previous=None, simple=False):
    window = min(windows, key=lambda item: abs(item.section-(max(1,target)-1)//item.bars))
    if previous and previous.window == window and simple:
        by_id = {hit.id: hit for hit in window.hits}
        groups = (tuple(by_id[identifier] for identifier in identifiers) for identifiers in previous.rounds)
    else:
        core = {0, 1, 11}
        groups = (tuple(hit for hit in window.hits if (hit.pad in core) == first) for first in (True, False))
    batches = tuple(thinned for hits in groups
                    if (thinned := _thin(tuple(sorted(hits, key=lambda hit: hit.tick)), song.ppq, simple)))
    return _build(song, window, batches, '本地拆轮')


def drum_context(song, windows, previous, target=None):
    window_rows=[]
    for index, window in enumerate(windows, 1):
        base = (window.first_bar - 1) * BEATS_PER_BAR * song.ppq
        window_rows.append({'index':index,'first_bar':window.first_bar,'bars':window.bars,
                            'bpm':_tempo(song, window),
                            'hits':[[hit.id,round((hit.tick-base)/song.ppq, 4),hit.pad,hit.velocity]
                                    for hit in window.hits]})
    context = {'requested_first_bar':target,'windows':window_rows,
               'pads':{hit.pad:_PADS[hit.pad].label for window in windows for hit in window.hits}}
    if previous:
        context['previous']={'first_bar':previous.window.first_bar,'rounds':previous.rounds}
    return context


def plan_from_ai(song, windows, response):
    index, rounds = response.get('window'), response.get('rounds')
    if type(index) is not int or not 1 <= index <= len(windows):
        raise ValueError('AI 选了未提供的小节')
    if not isinstance(rounds,list) or not 1 <= len(rounds) <= 4:
        raise ValueError('鼓轨教学需要一到四轮')
    window = windows[index-1]
    by_id = {hit.id:hit for hit in window.hits}
    used, batches = set(), []
    for ids in rounds:
        if not isinstance(ids,list) or not ids or len(ids) > len(by_id):
            raise ValueError('每轮至少需要一个实际鼓点')
        if any(type(identifier) is not int or identifier not in by_id or identifier in used for identifier in ids):
            raise ValueError('AI 返回了重复或不存在的鼓点')
        if len(set(ids)) != len(ids):
            raise ValueError('同一个鼓点重复出现在教学中')
        used.update(ids)
        hits = tuple(by_id[identifier] for identifier in ids)
        if max(Counter(hit.tick for hit in hits).values()) > 2:
            raise ValueError('同一轮同一时刻最多敲两个 Pad')
        batches.append(hits)
    return _build(song,window,batches,'AI 拆轮')
