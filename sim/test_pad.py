"""Track recording, tempo transport, arrangement history and export regression cases."""
import json
from array import array
import sys
import tempfile
import unittest
import wave
import zipfile
from dataclasses import asdict, replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from music_core import FrameParser, encode_packet
from pad_arrange import (Batch, Clip, Draft, History, Project, Strike, Take, Track,
                         change_repeats, clip_hits, edit_strikes, import_track, project_hits,
                         replace_clip, trim_clip, update_clips)
from pad_audio import _aligned_attack
from pad_loop import Playback
from pad_presets import ImportedSample, PresetBank
from pad_project_io import export_wav, load_project, save_project
from pad_session import Performance
from pad_teaching import PAD_COLORS, Cue, active_cues, make_teaching


def hit(beat, batch=1, label='底鼓', voice='a-kick', velocity=90):
    return Strike(beat, label, (voice,), velocity, batch)


class ArrangementTests(unittest.TestCase):
    def test_import_places_takes_and_repeats_only_flagged_batches(self):
        draft = Draft((Take(1, 0, 2, (hit(0), hit(4)), True),
                       Take(2, 2, 1, (hit(1, 2, '军鼓', 'a-snare'),))), pending=True)
        track = import_track(draft, '鼓', 4, 3)
        clip, = track.clips
        self.assertEqual(clip.start, 4)
        self.assertEqual([(h.beat, h.batch) for h in clip.hits], [(9, 2)])
        self.assertEqual([h.beat for h in clip.loops[0].hits], [0, 4])
        self.assertEqual((clip.bars, clip.loops[0].repeats), (6, 3))
        self.assertEqual([b.repeat for b in clip.batches], [True, False])
        self.assertEqual([h.beat for h in project_hits(Project(tracks=(track,)))], [16, 20, 24, 25, 28, 32, 36])

    def test_trim_preserves_the_phase_and_excludes_later_single_take(self):
        draft = Draft((Take(1, 0, 2, (hit(0), hit(5)), True),
                       Take(2, 2, 1, (hit(1, 2),))))
        clip, = import_track(draft, '鼓', 0, 3).clips
        cropped = trim_clip(clip, 1, 2)
        self.assertEqual((cropped.start, cropped.bars), (1, 1))
        self.assertEqual([(h.beat, h.batch) for h in clip_hits(cropped)], [(1, 1)])
        self.assertEqual([h.beat for h in cropped.loops[0].hits], [0, 5])

    def test_editing_loop_sources_affects_every_repeat_but_preserves_single_takes(self):
        draft = Draft((Take(1, 3, 1, (hit(0),), True),
                       Take(2, 4, 1, (hit(1, 2),))))
        track = import_track(draft, '鼓', 0, 4)
        clip, = track.clips
        changed = change_repeats(clip, 0, 2)
        changed = edit_strikes(changed, {(0, 0): hit(0.5, velocity=44)}, [(0, hit(2))])
        project = Project(tracks=(replace(track, clips=(changed,)),))
        self.assertEqual(project.end_bar, 2)
        self.assertEqual([(note.beat, note.velocity) for note in project_hits(project)],
                         [(0.5, 44), (2, 90), (4.5, 44), (5, 90), (6, 90)])
        self.assertEqual([note.beat for note in project_hits(project, 4, 5)], [4.5])
        with self.assertRaisesRegex(ValueError, '超出'):
            edit_strikes(changed, {(0, 0): hit(4)})

    def test_move_validates_simultaneous_clip_changes(self):
        a = Clip(0, 1, (), ())
        b = replace(a, start=1)
        project = Project(tracks=(Track('鼓', (a, b)),))
        moved = update_clips(project, {(0, 0): replace(a, start=1), (0, 1): replace(b, start=2)})
        self.assertEqual([clip.start for clip in moved.tracks[0].clips], [1, 2])
        with self.assertRaisesRegex(ValueError, '重叠'):
            update_clips(project, {(0, 0): replace(a, start=1)})

    def test_trim_and_multiple_undo_redo_are_independent(self):
        clip = Clip(2, 2, (hit(1), hit(5)), (Batch(1, 0, 2, True),))
        original = Project(tracks=(Track('鼓', (clip,)),))
        project = History(original)
        draft = History(Draft())
        project.commit(replace_clip(project.value, 0, 0, trim_clip(clip, 1, 2)))
        shortened = project.value
        self.assertEqual(shortened.tracks[0].clips[0].start, 3)
        self.assertEqual(shortened.tracks[0].clips[0].hits[0].beat, 1)
        project.commit(replace_clip(project.value, 0, 0, replace(shortened.tracks[0].clips[0], start=7)))
        self.assertTrue(project.undo())
        self.assertEqual(project.value, shortened)
        self.assertTrue(project.undo())
        self.assertEqual(project.value, original)
        self.assertTrue(project.redo())
        self.assertTrue(project.redo())
        self.assertEqual(project.value.tracks[0].clips[0].start, 7)
        self.assertFalse(draft.undo())


class AudioTests(unittest.TestCase):
    def test_align_attack_keeps_one_millisecond_of_preroll(self):
        samples = array('h', [0] * 450 + [1000, -16000, 16000])
        aligned = _aligned_attack(samples.tobytes())
        self.assertEqual(aligned, samples[406:].tobytes())
        immediate = samples[450:].tobytes()
        self.assertIs(_aligned_attack(immediate), immediate)


class PlaybackTests(unittest.TestCase):
    def test_start_wrap_boundary_and_resume(self):
        clock = Playback(120)
        pulse = hit(4)
        clock.start(10, 4, 8, (pulse,), repeat=True)
        self.assertEqual(clock.advance(10)[0], [pulse])
        self.assertEqual(clock.advance(12)[0], [pulse])
        clock.pause(12.25)
        self.assertEqual(clock.beat_at(25), 4.5)
        clock.resume(25)
        self.assertEqual(clock.beat_at(25.75), 6)

    def test_finite_playback_finishes_without_extra_boundary_event(self):
        clock = Playback(120)
        clock.start(10, 0, 8, (hit(0), hit(8)))
        self.assertEqual(clock.advance(10)[0], [hit(0)])
        self.assertEqual(clock.advance(14)[0], [])
        self.assertFalse(clock.playing)
        self.assertEqual(clock.beat_at(16), 8)


class SessionTests(unittest.TestCase):
    def test_keys_commit_repeat_when_next_capture_or_import_begins(self):
        with tempfile.TemporaryDirectory() as directory:
            audio = mock.Mock()
            audio.sounds = {}
            with mock.patch('pad_session.time.perf_counter', return_value=10) as now:
                performance = Performance(audio, PresetBank(directory))
                try:
                    performance.set_bpm(120)
                    performance.set_section(0, 2)
                    performance.control(2)
                    now.return_value = 12.5
                    performance.strike(0, 60)
                    now.return_value = 13
                    performance.control(2)
                    self.assertFalse(performance.snapshot().draft.takes[0].repeat)
                    performance.control(3)
                    self.assertTrue(performance.snapshot().draft.takes[0].repeat)
                    performance.set_section(1)
                    now.return_value = 14
                    performance.control(2)
                    now.return_value = 16.75
                    performance.strike(1, 100)
                    now.return_value = 17
                    performance.control(2)
                    state = performance.snapshot()
                    self.assertEqual([t.repeat for t in state.draft.takes], [True, False])
                    self.assertEqual([t.number for t in state.draft.takes], [1, 2])
                    index = performance.add_track(4, 3)
                    self.assertEqual(index, 0)
                    self.assertFalse(performance.snapshot().draft.pending)
                    result = performance.project_snapshot()[0]
                    self.assertEqual(result.bpm, 120)
                    self.assertEqual([(h.beat, h.velocity) for h in project_hits(result)],
                                     [(17, 60), (25, 60), (25.5, 100), (33, 60)])
                    performance.edit_project_history()
                    self.assertFalse(performance.project_snapshot()[0].tracks)
                    self.assertEqual(len(performance.snapshot().draft.takes), 2)
                finally:
                    performance.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_third_section_uses_selected_length_without_an_eight_beat_default(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=20) as now:
            performance = Performance(mock.Mock(), PresetBank(directory))
            try:
                performance.set_bpm(120)
                self.assertIsNone(performance.snapshot().bars)
                performance.control(2)
                self.assertFalse(performance.snapshot().recording)
                performance.set_section(2, 3)
                self.assertEqual((performance.snapshot().section, performance.snapshot().beat), (2, 24))
                self.assertEqual(PresetBank(directory).preferred_segment_bars(), 3)
                performance.control(2)
                now.return_value = 22.25
                performance.strike(0, 101)
                with self.assertRaisesRegex(ValueError, '结束录制'):
                    performance.set_section(3)
                now.return_value = 28
                with performance.lock:
                    performance._advance(now.return_value)
                take, = performance.snapshot().draft.takes
                self.assertEqual((take.start, take.bars, take.hits[0].beat), (6, 3, 0.5))

                performance.control(1)
                self.assertEqual(performance.snapshot().beat, 24)
                self.assertEqual((performance.playback.first, performance.playback.end), (24, 36))
                track = performance.add_track(6, 1)
                clip, = performance.project_snapshot()[0].tracks[track].clips
                self.assertEqual((clip.start, clip.bars), (6, 3))
                self.assertEqual(project_hits(performance.project_snapshot()[0])[0].beat, 24.5)
                performance.set_section(2, 1)
                self.assertEqual(performance.snapshot().beat, 8)
                self.assertEqual(performance.snapshot().draft.takes[0], take)
            finally:
                performance.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_latest_short_loop_does_not_shorten_earlier_loop_or_repeat_single(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10) as now:
            audio = mock.Mock()
            audio.sounds = {}
            performance = Performance(audio, PresetBank(directory))
            try:
                performance.set_bpm(120)
                performance.set_section(0, 2)
                performance.draft.commit(Draft((
                    Take(1, 0, 2, (hit(0), hit(4, 1, '底鼓变化', 'a-kick-soft')), True),
                    Take(2, 0, 1, (hit(0, 2, '军鼓', 'a-snare'),)),
                    Take(3, 0, 1, (hit(0, 3, '镲', 'a-crash'),)),
                ), pending=True))
                performance.control(3)
                def voices_at(moment):
                    with performance.lock:
                        audio.play.reset_mock()
                        now.return_value = moment
                        performance._advance(moment)
                        return [call.args[0] for call in audio.play.call_args_list]
                self.assertEqual(voices_at(10), [('a-kick',), ('a-crash',), ('a-snare',)])
                self.assertEqual(voices_at(12), [('a-kick-soft',), ('a-crash',)])
                self.assertEqual(voices_at(14), [('a-kick',), ('a-crash',)])
            finally:
                performance.close()


    @mock.patch.object(Performance, '_run', return_value=None)
    def test_long_project_plays_loop_selection_without_expanding_the_whole_arrangement(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10):
            performance = Performance(mock.Mock(), PresetBank(directory))
            try:
                performance.set_bpm(120)
                performance.draft.commit(Draft((Take(1, 0, 1, (hit(0),), True),)))
                performance.add_track(0, 1000000)
                self.assertEqual(performance.project_snapshot()[0].end_bar, 1000000)
                performance.change_view('project')
                performance.play_project(3, 4, repeat=True)
                self.assertEqual(performance.playback.hits, ())
                self.assertEqual([note.beat for note in performance.playback.advance(10)[0]], [12])
                self.assertEqual([note.beat for note in performance.playback.advance(12)[0]], [12])
                performance.play_project(0, 1000000, restart=True)
                self.assertEqual(performance.playback.hits, ())
                self.assertEqual([note.beat for note in performance.playback.advance(10)[0]], [0])
            finally:
                performance.close()


    @mock.patch.object(Performance, '_run', return_value=None)
    def test_studio_plays_matching_project_bars_and_import_is_undoable_without_doubling(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10) as now:
            audio = mock.Mock()
            audio.sounds = {}
            performance = Performance(audio, PresetBank(directory))
            try:
                clip = Clip(1, 3, (hit(0), hit(4, 1, '军鼓', 'a-snare'), hit(8)),
                            (Batch(1, 1, 3, False),))
                project = Project(120, (Track('鼓', (clip,)),))
                performance.load_project(project, {})
                performance.set_section(2, 1)
                self.assertEqual(performance.snapshot().bpm, 120)
                performance.control(2)
                now.return_value = 12.05
                performance.strike(2, 85)
                audio.play.assert_called_once_with(('a-hihat-closed',), 85)
                with performance.lock:
                    performance._advance(now.return_value)
                audio.play.assert_any_call(('a-snare',), 90, bus='loop')
                audio.play.assert_any_call(('a-hihat-closed',), 85)
                performance.control(2)
                self.assertEqual([t.start for t in performance.snapshot().unplaced.takes], [2])
                self.assertEqual(performance.add_track(2, 1), 1)
                self.assertFalse(performance.snapshot().unplaced.takes)
                self.assertEqual(len(performance.snapshot().draft.takes), 1)
                with self.assertRaisesRegex(ValueError, '没有录制'):
                    performance.add_track(2, 1)
                performance.control(1)
                self.assertEqual([h.voices for h in performance.playback.stream(8, 8.5)],
                                 [('a-snare',), ('a-hihat-closed',)])
                performance.edit_project_history()
                self.assertEqual(len(performance.snapshot().unplaced.takes), 1)
                performance.edit_project_history(redo=True)
                self.assertFalse(performance.snapshot().unplaced.takes)
                saved = Path(directory) / 'recorded.midi16'
                save_project(saved, performance.project_snapshot()[0], {})
                restored, _ = load_project(saved)
                performance.load_project(restored, {})
                self.assertFalse(performance.snapshot().unplaced.takes)
                self.assertEqual(len(restored.imported_takes), 1)
            finally:
                performance.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_record_count_in_clicks_four_times_then_starts_at_selected_bar(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10) as now:
            audio = mock.Mock()
            perf = Performance(audio, PresetBank(directory))
            try:
                clip = Clip(0, 2, (hit(0), hit(4, 1, '军鼓', 'a-snare')), (Batch(1, 0, 2, False),))
                perf.load_project(Project(120, (Track('伴奏', (clip,)),)), {})
                perf.set_section(1, 1)
                previous = Draft((Take(1, 0, 1, (hit(0),)),), pending=True)
                perf.draft.commit(previous)
                perf.control(2)
                self.assertTrue(perf.snapshot().counting_in)
                now.return_value = 10.25
                perf.strike(0, 100)
                perf.control(2)
                self.assertEqual(perf.snapshot().draft, previous)
                self.assertFalse(perf.snapshot().counting_in)

                audio.reset_mock()
                perf.control(2)
                for elapsed in (0, .5, 1, 1.5):
                    now.return_value = 10.25 + elapsed
                    self.assertTrue(perf.snapshot().counting_in)
                    with perf.lock:
                        perf._advance(now.return_value)
                self.assertEqual(audio.metronome.call_args_list, [
                    mock.call(accent=True), mock.call(accent=False),
                    mock.call(accent=False), mock.call(accent=False)])
                audio.play.assert_not_called()

                now.return_value = 12.25
                perf.strike(2, 87)
                with perf.lock:
                    perf._advance(now.return_value)
                self.assertFalse(perf.snapshot().counting_in)
                audio.play.assert_any_call(('a-snare',), 90, bus='loop')
                self.assertEqual(audio.metronome.call_count, 4)
                perf.control(2)
                take = perf.snapshot().draft.takes[-1]
                self.assertEqual((take.start, len(take.hits), take.hits[0].beat), (1, 1, 0))
            finally:
                perf.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_quantize_only_changes_recorded_onsets_and_keeps_hits_in_the_take(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10) as now:
            audio = mock.Mock()
            perf = Performance(audio, PresetBank(directory))
            try:
                perf.set_bpm(120)
                perf.set_section(1, 1)
                perf.set_quantize(True)
                perf.control(2)
                now.return_value = 11.98
                perf.strike(0, 109)
                self.assertFalse(perf.snapshot().captured)

                now.return_value = 12.05
                perf.strike(0, 60)
                audio.play.assert_called_with(('a-kick',), 60)
                self.assertAlmostEqual(perf.snapshot().captured[0].beat, 4.10)
                now.return_value = 12.28
                perf.strike(1, 89)
                perf.strike(2, 95)
                now.return_value = 12.82
                perf.strike(3, 77)
                now.return_value = 13.98
                perf.strike(0, 100)
                now.return_value = 14
                with perf.lock:
                    perf._advance(now.return_value)

                take, = perf.snapshot().draft.takes
                self.assertEqual(take.start, 1)
                self.assertEqual([(h.beat, h.velocity) for h in take.hits],
                                 [(0, 60), (.5, 89), (.5, 95), (1.75, 77), (3.75, 100)])
                self.assertEqual([h.voices for h in take.hits[1:3]],
                                 [('a-snare',), ('a-hihat-closed',)])

                perf.set_quantize(False)
                perf.control(2)
                now.return_value = 16.29
                perf.strike(1, 80)
                now.return_value = 16.75
                perf.control(2)
                original, uncorrected = perf.snapshot().draft.takes
                self.assertEqual(original, take)
                self.assertAlmostEqual(uncorrected.hits[0].beat, .58)
                perf.add_track(3, 1)
                project = perf.project_snapshot()[0]
                self.assertEqual([h.beat for h in project_hits(project) if h.batch == 1],
                                 [12, 12.5, 12.5, 13.75, 15.75])
            finally:
                perf.close()

    @mock.patch.object(Performance, '_run', return_value=None)
    def test_studio_wraps_project_backing_to_the_same_section(self, _worker):
        with tempfile.TemporaryDirectory() as directory, mock.patch('pad_session.time.perf_counter', return_value=10):
            audio = mock.Mock()
            perf = Performance(audio, PresetBank(directory))
            try:
                draft = Draft((Take(1, 1, 1, (hit(0),)),), pending=True)
                guide_hit = hit(0, 1, '军鼓', 'a-snare')
                clip = Clip(1, 1, (guide_hit,), (Batch(1, 1, 1, False),))
                perf.load_project(Project(120, (Track('伴奏', (clip,)),)), {})
                perf.draft.commit(draft)
                perf.set_section(1, 1)
                perf.control(3)
                for moment in (10, 12):
                    hits, _ = perf.playback.advance(moment)
                    self.assertEqual([h.voices for h in hits], [('a-kick',), ('a-snare',)])
            finally:
                perf.close()


class TeachingTests(unittest.TestCase):
    def test_pad_pulse_indicates_due_hits_without_lighting_future_beats(self):
        kick, hat = Cue(4.0, 0), Cue(4.0, 2)
        later = Cue(4.25, 1)
        cues = (kick, hat, later)
        self.assertFalse(active_cues(cues, 3.6, 62, True))
        self.assertFalse(active_cues(cues, 4.0, 62, False))
        self.assertEqual(active_cues(cues, 4.04, 62, True), {kick, hat})
        self.assertFalse(active_cues(cues, 4.16, 62, True))
        self.assertEqual(active_cues(cues, 4.26, 62, True), {later})

    def test_guide_has_stable_pad_colors_and_simultaneous_cues(self):
        guide = make_teaching({'title': '示例', 'bpm': 90, 'bars': 2, 'beats_per_bar': 4,
                              'events': [{'note': 60, 'beat': 0, 'duration_beats': 8}]})
        self.assertEqual(len(set(PAD_COLORS)), 16)
        self.assertEqual([step.preset for step in guide.steps], [0, 0, 3, 2])
        self.assertEqual({cue.pad for cue in guide.steps[1].cues if cue.beat == 3}, {2, 11})
        self.assertTrue(all(step.bars == 2 and step.section == 0 for step in guide.steps))


class ProjectFileTests(unittest.TestCase):
    def test_saved_custom_sample_round_trips_and_wav_respects_beats(self):
        sample = ImportedSample('自制鼓', b'\x00\x40\x00\x20' * 400)
        draft = Draft((Take(1, 0, 1, (hit(0, label=sample.label, voice=sample.voice),), True),))
        project = Project(120, (import_track(draft, '我的鼓', 1, 2),))
        with tempfile.TemporaryDirectory() as temp:
            file, wav = Path(temp) / 'saved.midi16', Path(temp) / 'saved.wav'
            save_project(file, project, {sample.voice: sample.pcm})
            restored, sounds = load_project(file)
            self.assertEqual(restored, project)
            self.assertEqual(sounds, {sample.voice: sample.pcm})
            export_wav(wav, restored, sounds)
            with wave.open(str(wav), 'rb') as stream:
                self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()), (1, 2, 44100))
                self.assertEqual(stream.getnframes(), 264600)
                self.assertEqual(stream.readframes(88200), bytes(176400))
                self.assertNotEqual(stream.readframes(10), bytes(20))


    def test_v1_edited_loop_occurrences_still_sound_the_same(self):
        clip = Clip(1, 3, (hit(0), hit(4.25, velocity=70), hit(9, 2)),
                    (Batch(1, 0, 1, True), Batch(2, 2, 1, False)))
        original = Project(120, (Track('旧工程', (clip,)),))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'old.midi16'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('project.json', json.dumps({'version': 1, 'project': asdict(original)}))
            loaded, _ = load_project(path)
            self.assertEqual(project_hits(loaded), project_hits(original))
            self.assertEqual(loaded.end_bar, original.end_bar)
            self.assertEqual(loaded.tracks[0].clips[0].loops[0].repeats, 1)
            save_project(path, loaded, {})
            self.assertEqual(load_project(path)[0], loaded)


class ProtocolTests(unittest.TestCase):
    def test_legacy_touch_and_fragmented_controls(self):
        parser = FrameParser()
        touch = encode_packet(0x90, [3, 60, 90, 0], 6)
        invalid = encode_packet(0x92, [4], 7)
        ack = encode_packet(0x93, [1], 8)
        keys = b''.join(encode_packet(0x92, [n], 9+n) for n in range(4))
        packets = parser.feed(touch + invalid + ack[:4])
        packets += parser.feed(ack[4:] + keys)
        self.assertEqual([kind for kind, _, _ in packets], [0x90, 0x93] + [0x92] * 4)
        self.assertEqual([p[0] for _, _, p in packets[2:]], list(range(4)))
        self.assertEqual(parser.errors, 1)


if __name__ == '__main__':
    unittest.main()
