"""Eight-beat timing and serial compatibility checks without hardware."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from music_core import FrameParser, encode_packet
from pad_loop import Loop


class TakeTests(unittest.TestCase):
    def test_first_take_replays_at_eight_beats(self):
        loop = Loop(120)
        loop.toggle_record(10)
        loop.hit(('kick',), 110, 10)
        loop.hit(('snare',), 75, 11.5)
        self.assertEqual(loop.advance(13.99, True)[0], [])
        replay, clicks = loop.advance(14.01, True)
        self.assertEqual(([hit.voices for hit in replay], clicks), ([('kick',)], 1))
        self.assertEqual([hit.beat for hit in loop.events], [0, 3])
        self.assertEqual(loop.recording_state(14.01), 'idle')
        self.assertEqual([hit.velocity for hit in loop.advance(15.51)[0]], [75])

    def test_overdub_undo_redo(self):
        loop = Loop(120)
        loop.toggle_record(0)
        loop.hit(('kick',), 90, 0.5)
        loop.toggle_record(1)
        loop.toggle_record(1.1)
        self.assertEqual(loop.recording_state(1.1), 'armed')
        loop.hit(('ignored',), 50, 3.9)
        loop.hit(('chord', 'triad'), 80, 4.25)
        loop.advance(8)
        self.assertEqual(len(loop.events), 2)
        self.assertEqual(loop.toggle_history(), 'undo')
        self.assertEqual([hit.voices for hit in loop.events], [('kick',)])
        self.assertEqual(loop.toggle_history(), 'redo')
        self.assertEqual([hit.voices for hit in loop.events], [('chord', 'triad'), ('kick',)])

    def test_reset_clears_committed_pending_and_undoable_hits(self):
        loop = Loop(120)
        loop.toggle_record(0)
        loop.hit(('kick',), 90, 0.5)
        loop.toggle_record(1)
        loop.toggle_record(1.1)
        loop.hit(('snare',), 80, 4.5)
        loop.advance(8)
        self.assertEqual(loop.toggle_history(), 'undo')
        loop.toggle_record(8.2)
        loop.hit(('chord',), 70, 12.25)
        self.assertEqual(loop.recording_state(12.25), 'recording')
        self.assertTrue(loop.events and loop.take)

        loop.reset()
        self.assertEqual(loop.bpm, 120)
        self.assertFalse(loop.playing)
        self.assertEqual(loop.beat_at(13), 0)
        self.assertEqual(loop.recording_state(13), 'idle')
        self.assertEqual(loop.events, ())
        self.assertFalse(loop.take)
        self.assertIsNone(loop.toggle_history())

        loop.toggle_record(14)
        loop.hit(('new',), 100, 14)
        replay, _clicks = loop.advance(18)
        self.assertEqual([(hit.beat, hit.voices) for hit in replay], [(0, ('new',))])

    def test_pause_resume_retains_position(self):
        loop = Loop(120)
        loop.toggle_play(10)
        loop.advance(11)
        loop.toggle_play(11)
        self.assertEqual(loop.beat_at(80), 2)
        loop.toggle_play(80)
        self.assertEqual(loop.beat_at(81), 4)
        loop.change_bpm(60, 81)
        self.assertEqual(loop.beat_at(82), 5)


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
