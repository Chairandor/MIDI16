"""Convert a verified score to step-by-step reference cues for the studio."""
from dataclasses import dataclass

from music_core import DEFAULT_NOTES
from pad_audio import CHORDS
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


@dataclass(frozen=True)
class Step:
    description: str
    section: int
    bars: int
    preset: int
    cues: tuple[Cue, ...]


@dataclass(frozen=True)
class Teaching:
    title: str
    steps: tuple[Step, ...]


def make_teaching(raw_score):
    score = validate_score(raw_score, DEFAULT_NOTES)
    events = score['events']
    bars = next(size for size in (4, 3, 2, 1) if score['bars'] % size == 0)
    steps = []
    chord_options = tuple((pad, {note % 12 for note in notes}) for pad, (_, notes) in enumerate(CHORDS[:6]))
    for section in range(score['bars'] // bars):
        first = section * bars * BEATS_PER_BAR
        end = first + bars * BEATS_PER_BAR
        lead = tuple(Cue(event['beat'], DEFAULT_NOTES.index(event['note']))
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
        if lead:
            steps.append(Step('旋律 · 跟着彩色拍位录旋律。', section, bars, 2, lead))
    return Teaching(score['title'], tuple(steps))
