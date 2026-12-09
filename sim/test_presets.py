"""Persistence checks for user presets and locally imported audio."""
import json
import sys
import tempfile
import unittest
import wave
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'host'))
from pad_audio import PRESETS, Pad
from pad_presets import ImportedSample, PresetBank


class PresetBankTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bank = PresetBank(self.root)

    def test_import_copy_and_reopen(self):
        sample = ImportedSample('自制底鼓', b'\x01\x00\xff\xff' * 30)
        base = PRESETS[0]
        pad = Pad(sample.label, (sample.voice,))
        preset = replace(base, name='现场鼓组', pads=(pad, *base.pads[1:]))
        self.assertEqual(self.bank.save_preset(preset, sample=sample), 0)
        reopened = PresetBank(self.root)
        self.assertEqual(reopened.custom[0].pads, preset.pads)
        self.assertEqual(reopened.samples, {sample.voice: sample.label})
        with wave.open(str(reopened.sample_path(sample.voice)), 'rb') as f:
            self.assertEqual((f.getnchannels(), f.getsampwidth(), f.getframerate()), (1, 2, 44100))
            self.assertEqual(f.readframes(f.getnframes()), sample.pcm)

        revised = replace(preset, pads=(PRESETS[2].pads[4], *preset.pads[1:]))
        reopened.save_preset(revised, index=0)
        again = PresetBank(self.root)
        self.assertEqual(again.custom[0].pads[0], PRESETS[2].pads[4])
        self.assertEqual(again.samples, {sample.voice: sample.label})
        self.assertEqual(PRESETS[0].pads[0], base.pads[0])

    def test_duplicate_and_stale_writers_preserve_saved_presets(self):
        stale = PresetBank(self.root)
        self.bank.save_preset(replace(PRESETS[0], name='台上'))
        with self.assertRaisesRegex(ValueError, '重复'):
            self.bank.save_preset(replace(PRESETS[1], name='台上'))
        with self.assertRaisesRegex(ValueError, '另一个窗口'):
            stale.save_preset(replace(PRESETS[2], name='台下'))
        self.assertEqual([p.name for p in PresetBank(self.root).custom], ['台上'])

    def test_invalid_library_is_retained(self):
        broken = {'version': 1, 'samples': {'../other': '音频'}, 'presets': []}
        self.bank.file.write_text(json.dumps(broken), encoding='utf-8')
        bank = PresetBank(self.root)
        self.assertTrue(bank.error)
        with self.assertRaises(ValueError):
            bank.save_preset(replace(PRESETS[0], name='恢复'))
        self.assertEqual(json.loads(self.bank.file.read_text(encoding='utf-8')), broken)


if __name__ == '__main__':
    unittest.main()
