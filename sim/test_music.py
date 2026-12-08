"""Run: python -m unittest discover -s sim -v (from package root)."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'host'))
from music_core import (DEFAULT_NOTES,FrameParser,encode_packet,load_score,validate_score,
                        practice_summary,pcm_for_note)

class ProtocolTests(unittest.TestCase):
    def test_fragments_noise_bad_xor_recovery(self):
        p=FrameParser();good=encode_packet(0x90,[0,60,90,0],7)
        bad=bytearray(good);bad[-1]^=1
        stream=b'noise'+bytes(bad)+b'\xa5\x5a\x90\xff\x00'+good
        out=[]
        for byte in stream:out.extend(p.feed(bytes([byte])))
        self.assertEqual(out,[(0x90,7,bytes([0,60,90,0]))]);self.assertGreaterEqual(p.errors,2)
    def test_payload_can_contain_headers(self):
        raw=bytes([0xAA,0x55,0xA5,0x5A]+[1]*12)
        self.assertEqual(FrameParser().feed(encode_packet(0x80,raw))[0][2],raw)
    def test_semantically_invalid_events_rejected(self):
        self.assertEqual(FrameParser().feed(encode_packet(0x90,[16,60,90,0])),[])
    def test_rtl_uart_capture(self):
        path=ROOT/'sim/captured_uart.hex'
        if not path.exists():self.skipTest('先运行 tb_music 生成真实 RTL UART 回环结果')
        data=bytes(int(x,16) for x in path.read_text().split())
        p=FrameParser();packets=p.feed(data)
        self.assertEqual(p.errors,0);self.assertEqual(len(p.buffer),0)
        hits=[d for k,s,d in packets if k==0x90]
        self.assertEqual(len(hits),20)
        self.assertEqual([d[0] for d in hits],[0,0]+list(range(16))+[1,2])
        self.assertEqual(hits[18][1],63)
        self.assertEqual([hits[2+i][1] for i in range(16)],DEFAULT_NOTES)
        raw=[d for k,s,d in packets if k==0x80]
        self.assertEqual(len(raw),3);self.assertEqual(raw[0],bytes([100]*16))
        maps=[d for k,s,d in packets if k==0x91]
        self.assertTrue(any(d[1]==1 and d[6+1]==63 for d in maps))
        self.assertTrue(any(d[5]==1 for d in maps))
    def test_full_fifo_uart_capture(self):
        path=ROOT/'sim/captured_fifo.hex'
        if not path.exists():self.skipTest('先运行 tb_fifo')
        p=FrameParser();packets=p.feed(bytes(int(x,16) for x in path.read_text().split()))
        hits=[d for k,s,d in packets if k==0x90]
        self.assertEqual(p.errors,0);self.assertEqual(len(hits),32)
        self.assertEqual([d[3] for d in hits],list(range(32)))

class ScoreTests(unittest.TestCase):
    def setUp(self):self.score=load_score(ROOT/'scores/morning_grid.json')
    def test_four_bar_demo(self):
        self.assertEqual(len(self.score['events']),14)
        self.assertEqual(self.score['events'][-1]['beat']+self.score['events'][-1]['duration_beats'],16)
    def test_unsupported_note_nan_and_overlap(self):
        for field,value in [('note',59),('beat',float('nan')),('duration_beats',5),('velocity',True)]:
            with self.subTest(field=field):
                s=json.loads(json.dumps(self.score));s['events'][0][field]=value
                with self.assertRaises(ValueError):validate_score(s,DEFAULT_NOTES)
    def test_feedback_uses_timing_and_note(self):
        performed=[(e['beat']*60/self.score['bpm']+0.05,e['note']) for e in self.score['events']]
        result=practice_summary(self.score,performed)
        self.assertEqual(result['matched'],14);self.assertEqual(result['mean_abs_ms'],50)
        self.assertEqual(practice_summary(self.score,[])['missed'],14)
    def test_pcm_nonzero_bounded(self):
        import array
        a=array.array('h');a.frombytes(pcm_for_note(60))
        self.assertGreater(max(a),1000);self.assertEqual(len(a),19845)

class AIContractTests(unittest.TestCase):
    def run_response(self,score):
        import io,tempfile
        from ai_composer import compose
        response=io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(score)}}]}).encode())
        with tempfile.TemporaryDirectory() as d:
            config=Path(d)/'config.json'
            config.write_text(json.dumps({'api_url':'https://example.invalid/v1/chat/completions',
                                          'model':'test-model','api_key':'test-not-a-real-key'}))
            with mock.patch('urllib.request.urlopen',return_value=response) as call:
                result=compose(config,DEFAULT_NOTES,'原创短曲')
                request=call.call_args.args[0]
                sent=json.loads(request.data)
                self.assertEqual(sent['model'],'test-model')
                self.assertIn('available_midi_notes',sent['messages'][0]['content'])
                return result
    def test_valid_mock_api_response(self):
        score=load_score(ROOT/'scores/morning_grid.json')
        self.assertEqual(self.run_response(score)['bpm'],80)
    def test_invalid_mock_api_response_rejected(self):
        score=load_score(ROOT/'scores/morning_grid.json');score['events'][0]['note']=1
        with self.assertRaises(ValueError):self.run_response(score)

if __name__=='__main__':unittest.main()
