"""MIDI drum extraction and teaching plans share the actual source timings."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mido

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from ai_assistant import SiliconFlowClient
from api_settings import APIConfig
from pad_drum_lesson import drum_context, drum_windows, local_drum_plan, plan_from_ai, read_drum_song
from pad_presets import PresetBank
from score_library import midi_to_score
from pad_session import Performance


def drum_midi(include_melody=False):
    midi = mido.MidiFile(type=0, ticks_per_beat=960)
    track = midi.add_track()
    track.append(mido.MetaMessage('set_tempo', tempo=750000))
    track.append(mido.MetaMessage('lyrics', text='private lyrics'))
    for note, velocity, delay in ((35, 35, 0), (36, 88, 0), (39, 85, 0), (66, 75, 0),
                                  (36, 96, 320), (36, 68, 200), (66, 85, 600),
                                  (35, 92, 15360-1120), (66, 80, 320)):
        track.append(mido.Message('note_on', channel=9, note=note, velocity=velocity, time=delay))
    if include_melody:
        track.append(mido.Message('note_on', channel=1, note=45, velocity=65, time=0))
        track.append(mido.Message('note_on', channel=3, note=56, velocity=91, time=0))
        track.append(mido.Message('note_on', channel=3, note=61, velocity=96, time=320))
    data = io.BytesIO()
    midi.save(file=data)
    return data.getvalue()


class DrumLessonTests(unittest.TestCase):
    def setUp(self):
        self.song = read_drum_song(drum_midi(), 'demo.mid')
        self.windows = drum_windows(self.song, 4)

    def test_uses_tempo_at_first_note_after_initial_silent_setup(self):
        midi = mido.MidiFile(type=0, ticks_per_beat=480)
        track = midi.add_track()
        track.extend((
            mido.MetaMessage('set_tempo', tempo=600000, time=1),
            mido.MetaMessage('set_tempo', tempo=960000, time=20),
            mido.Message('note_on', channel=9, note=36, velocity=84, time=459),
            mido.Message('note_on', note=60, velocity=84),
            mido.Message('note_off', note=60, time=480),
        ))
        data = io.BytesIO()
        midi.save(file=data)
        raw = data.getvalue()
        song = read_drum_song(raw, 'demo.mid')
        plan = local_drum_plan(song, drum_windows(song, 4))
        melody, _ = midi_to_score(raw, range(128))
        self.assertEqual(plan.bpm, 62)
        self.assertEqual(melody['bpm'], 62)

    def test_retains_unquantized_source_ticks_velocity_and_deduplicates_one_pad(self):
        self.assertEqual(len(self.song.hits), 8)
        starts = [hit for hit in self.song.hits if hit.tick == 0]
        self.assertEqual([(hit.note, hit.pad, hit.velocity) for hit in starts],
                         [(36, 0, 88), (66, 6, 75), (39, 11, 85)])
        plan = local_drum_plan(self.song, self.windows)
        first, second = plan.teaching.steps
        self.assertEqual((plan.window.first_bar, plan.bpm, first.preset, first.bars), (1, 80, 0, 4))
        self.assertIn((320 / 960, 96), [(cue.beat, cue.velocity) for cue in first.cues])
        self.assertEqual({cue.pad for cue in second.cues}, {6})

    def test_revise_can_reduce_density_on_the_same_original_grid(self):
        original = local_drum_plan(self.song, self.windows)
        revised = local_drum_plan(self.song, self.windows, previous=original, simple=True)
        self.assertEqual(original.window, revised.window)
        self.assertEqual(len(original.rounds), len(revised.rounds))
        self.assertLess(sum(map(len,revised.rounds)), sum(map(len,original.rounds)))
        for after, before in zip(revised.rounds, original.rounds, strict=True):
            self.assertLessEqual(set(after),set(before))

    def test_ai_chooses_actual_ids_and_cannot_repeat_or_invent_hits(self):
        for rounds in ([[1,2,3]], [[1],[1]], [[99]], [[1,1]], [[True]]):
            with self.assertRaises(ValueError):
                plan_from_ai(self.song,self.windows,{'window':1,'rounds':rounds})
        peek = self.windows[1]
        response = {'window':2,'rounds':[[peek.hits[0].id], [peek.hits[1].id]]}
        lesson = plan_from_ai(self.song,self.windows,response)
        self.assertEqual(lesson.method,'AI 拆轮')
        self.assertEqual([(s.section,s.cues[0].beat) for s in lesson.teaching.steps],
                         [(1,16),(1,16+320/960)])

    def test_ai_uses_existing_client_with_compact_midi_data(self):
        context = drum_context(self.song,self.windows,None,5)
        client = SiliconFlowClient(APIConfig(model='test-model',api_key='example-test-key'))
        response = {'choices':[{'message':{'content':'{"action":"drums","reply":"挑到一段","window":2,"rounds":[[7],[8]]}'}}]}
        with mock.patch.object(client,'_request',return_value=response) as request:
            self.assertEqual(client.ask_drums('拆成两轮',context)['action'],'drums')
        payload = repr(request.call_args.args[0]['messages'])
        self.assertNotIn('private lyrics',payload)
        self.assertNotIn('demo.mid',payload)
        self.assertIn('first_bar',payload)

    @mock.patch.object(Performance,'_run',return_value=None)
    def test_preview_combines_rounds_at_the_original_excerpt_tempo(self,_worker):
        plan = local_drum_plan(self.song,self.windows,target=5)
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter',return_value=10):
            audio=mock.Mock()
            audio.sounds={}
            perf=Performance(audio,PresetBank(directory))
            try:
                perf.play_drum_preview(plan)
                starts=[(time,hit.voices,hit.velocity) for time,hit in perf.preview]
                self.assertEqual(starts,[(10,('a-kick',),92),(10.25,('e-percs-tom-01',),80)])
                perf.apply_teaching_step(plan.teaching.steps[0],bpm=plan.bpm)
                self.assertEqual((perf.snapshot().section,perf.snapshot().bpm),(1,80))
                self.assertFalse(perf.preview)
            finally:
                perf.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_drum_audition_keeps_pitched_midi_outside_the_default_pad_scale(self, _worker):
        song = read_drum_song(drum_midi(include_melody=True), 'demo.mid')
        plan = local_drum_plan(song, drum_windows(song, 4), target=5)
        self.assertEqual([note.pitch for note in plan.melody], [56, 61])
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10):
            audio = mock.Mock()
            audio.sounds = {}
            perf = Performance(audio, PresetBank(directory))
            try:
                perf.play_drum_preview(plan)
                self.assertEqual(len(perf.preview), 4)
                self.assertEqual(tuple(audio.prepare_note_voices.call_args.args[0]), (56, 61))
                heard = [(when, hit.voices, hit.velocity) for when, hit in perf.preview]
                self.assertIn((10.25, ('note-56',), 91), heard)
                self.assertIn((10.5, ('note-61',), 96), heard)
                self.assertIn((10, ('a-kick',), 92), heard)
            finally:
                perf.close()
