
import io
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

import mido

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from music_core import DEFAULT_NOTES, SAMPLE_RATE
from pad_arrange import project_hits
from pad_audio import MIDI_PITCHES, PEDAL, PEDAL_VOICE, PRESETS
from pad_presets import PresetBank
from pad_project_io import export_wav, load_project, save_project
from pad_session import Performance
from pad_teaching import make_teaching
from score_library import midi_to_score


class PresetAndSustainTests(unittest.TestCase):
    @mock.patch.object(Performance, '_run', return_value=None)
    def test_imported_chromatic_notes_load_all_needed_guide_layouts(self, _worker):
        midi = mido.MidiFile(ticks_per_beat=480)
        track = midi.add_track()
        for note in range(59, 76):
            track.append(mido.Message('note_on', note=note, velocity=84))
            track.append(mido.Message('note_off', note=note, time=120))
        data = io.BytesIO()
        midi.save(file=data)
        with self.assertRaisesRegex(ValueError, '移调'):
            midi_to_score(data.getvalue(), DEFAULT_NOTES)
        score, _ = midi_to_score(data.getvalue(), MIDI_PITCHES)
        self.assertEqual([n['note'] for n in score['events']], list(range(59, 76)))
        lesson = make_teaching(score)
        melody = [step for step in lesson.steps if step.preset == 2]
        self.assertEqual([len(step.cues) for step in melody], [16, 1])
        self.assertEqual(sum(len(step.cues) for step in melody), 17)
        layouts = tuple(step.layout for step in melody if step.layout is not None)
        self.assertEqual(len(layouts), 2)
        with tempfile.TemporaryDirectory() as directory:
            audio = mock.Mock()
            audio.sounds = {}
            bank = PresetBank(directory)
            perf = Performance(audio, bank)
            try:
                perf.apply_teaching_step(lesson.steps[0], layouts=layouts)
                self.assertEqual(perf.presets[len(PRESETS):], layouts)
                self.assertFalse(bank.custom)
                perf.apply_teaching_step(melody[1])
                self.assertEqual(perf.presets[perf.snapshot().preset], melody[1].layout)
                perf.clear_teaching_presets()
                self.assertEqual(perf.presets, PRESETS)
                self.assertEqual(perf.snapshot().preset, 2)
            finally:
                perf.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_pedal_assignment_is_saved_and_recorded_notes_keep_their_release(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10) as now:
            audio = mock.Mock()
            audio.sounds = {}
            bank = PresetBank(directory)
            perf = Performance(audio, bank)
            try:
                perf.save_preset(2, '延音练习', 15, PEDAL)
                self.assertEqual(PresetBank(directory).custom[0].pads[15].voices, (PEDAL_VOICE,))
                perf.set_section(0, 1)
                perf.set_bpm(120)
                perf.control(2)
                now.return_value = 12.0
                perf.strike(15, 98)
                self.assertTrue(perf.snapshot().sustain)
                now.return_value = 12.25
                perf.strike(0, 91)
                audio.play.assert_any_call(('note-60-sustain',), 91)
                now.return_value = 12.75
                perf.strike(15, 98)
                self.assertFalse(perf.snapshot().sustain)
                audio.release_pedal.assert_called_once()
                perf.control(2)
                note, = perf.snapshot().draft.takes[0].hits
                self.assertEqual((note.voices, note.duration), (('note-60-sustain',), .5))
                perf.add_track(0, 1)
                project = perf.project_snapshot()[0]
                path, wav = Path(directory) / 'pedal.midi16', Path(directory) / 'pedal.wav'
                save_project(path, project, {})
                restored, _ = load_project(path)
                self.assertEqual(project_hits(restored)[0].duration, .5)
                sound = array('h', [12000] * (3 * SAMPLE_RATE)).tobytes()
                export_wav(wav, restored, {'note-60-sustain': sound})
                with wave.open(str(wav), 'rb') as track:
                    track.setpos(round(.3 * SAMPLE_RATE))
                    self.assertTrue(any(track.readframes(1)))
                    track.setpos(round(.9 * SAMPLE_RATE))
                    self.assertEqual(track.readframes(1), b'\0\0')
            finally:
                perf.close()
