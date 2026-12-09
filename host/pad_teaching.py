"""Convert a verified score to step-by-step reference cues for the studio."""
from dataclasses import dataclass

from music_core import DEFAULT_NOTES, note_name
from pad_audio import CHORDS, MIDI_PITCHES, PRESETS, Pad, Preset, note_voice
from pad_loop import BEATS_PER_BAR
from score_model import validate_score


PAD_COLORS = (
    '#ff7176', '#ffae60', '#f5dc62', '#b9df68',
    '#61e197', '#56e1cb', '#64ccf3', '#759bff',
    '#a094ff', '#c284ef', '#f47ce2', '#ffa0bd',
    '#dba57e', '#d4e4af', '#9bcbc8', '#e4e7f4',
)


def _tint(color):
    target = (34, 43, 54)
    mixed = (round(int(color[index:index + 2], 16) * .28 + base * .72)
             for index, base in zip((1, 3, 5), target, strict=True))
    return '#' + ''.join(f'{channel:02x}' for channel in mixed)


PAD_GLOWS = tuple(_tint(color) for color in PAD_COLORS)


@dataclass(frozen=True)
class Cue:
    beat: float
    pad: int
    velocity: int = 90


@dataclass(frozen=True)
class Step:
    description: str
    section: int
    bars: int
    preset: int
    cues: tuple[Cue, ...]
    layout: Preset | None = None


@dataclass(frozen=True)
class Teaching:
    title: str
    steps: tuple[Step, ...]


def active_cues(cues, beat, bpm, playing):
    if not playing:
        return frozenset()
    pulse = .12 * bpm / 60
    return frozenset(cue for cue in cues if 0 <= beat - cue.beat <= pulse)


def melody_steps(events, section, bars):
    pitches = sorted({pitch for _, pitch, _ in events})
    steps = []
    for first in range(0, len(pitches), 16):
        notes = pitches[first:first + 16]
        required = set(notes)
        layout = None
        if not required.issubset(DEFAULT_NOTES):
            # Preserve positions for C-major notes already used by this round.
            grid = list(DEFAULT_NOTES)
            vacancies = iter(i for i, note in enumerate(grid) if note not in required)
            for note in notes:
                if note not in grid:
                    grid[next(vacancies)] = note
            guides = tuple(Pad(note_name(note), (note_voice(note),)) for note in grid)
            layout = Preset(f'教学旋律 · 第{section + 1}段 第{first // 16 + 1}组',
                            '原 MIDI 音高', PRESETS[2].color, guides)
        else:
            grid = DEFAULT_NOTES
        cues = tuple(Cue(beat, grid.index(note), velocity) for beat, note, velocity in events if note in required)
        description = '旋律 · 跟着彩色拍位录旋律。'
        if len(pitches) > 16:
            description = f'旋律 · 第 {first // 16 + 1} 组音高'
        steps.append(Step(description, section, bars, 2, cues, layout))
    return tuple(steps)


def make_teaching(raw_score):
    score = validate_score(raw_score, MIDI_PITCHES)
    events = score['events']
    bars = next(size for size in (4, 3, 2, 1) if score['bars'] % size == 0)
    steps = []
    chord_options = tuple((pad, {note % 12 for note in notes}) for pad, (_, notes) in enumerate(CHORDS[:6]))
    for section in range(score['bars'] // bars):
        first = section * bars * BEATS_PER_BAR
        end = first + bars * BEATS_PER_BAR
        lead = tuple((event['beat'], event['note'], event['velocity'])
                     for event in events if first <= event['beat'] < end)
        drum, hat, chords = [], [], []
        for beat in range(first, end, BEATS_PER_BAR):
            drum.extend(Cue(beat + offset, pad) for offset, pad in ((0, 0), (1, 1), (2, 0), (3, 1)))
            hat.extend(Cue(beat + offset, 2) for offset in (0, 0.5, 1, 1.5, 2, 2.5, 3))
            hat.append(Cue(beat + 3, 11))
            tones = [(event['note'] % 12, min(beat + 4, event['beat'] + event['duration_beats'])
                      - max(beat, event['beat'])) for event in events
                     if event['beat'] < beat + 4 and event['beat'] + event['duration_beats'] > beat]
            chord, _ = max(chord_options, key=lambda option: sum(weight for pitch, weight in tones if pitch in option[1]))
            chords.extend((Cue(beat, chord), Cue(beat + 2, chord)))
        steps.extend((
            Step('鼓组 · 先录底鼓和军鼓。', section, bars, 0, tuple(drum)),
            Step('鼓组 · 加踩镲，第 4 拍同时敲拍手。', section, bars, 0, tuple(hat)),
            Step('和弦 · 每小节敲两次和弦。', section, bars, 3, tuple(chords)),
        ))
        steps.extend(melody_steps(lead, section, bars))
    return Teaching(score['title'], tuple(steps))
