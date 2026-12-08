import copy
import io
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from api_settings import APIConfig
from client import SiliconFlowClient
from chat import MusicSession

SCORE = dict(title='Test', bpm=80, bars=1, beats_per_bar=4,
             events=[dict(note=60, beat=0, duration_beats=4, velocity=90)])
class Opener:
    def __init__(self, plan): self.plan=plan; self.requests=[]
    def open(self, req, timeout):
        self.requests.append(json.loads(req.data))
        return io.BytesIO(json.dumps({'choices':[{'message':{'content':json.dumps(self.plan)}}]}).encode())
class Tests(unittest.TestCase):
    def setUp(self):
        self.opener=Opener(dict(action='compose',reply='ok',score=copy.deepcopy(SCORE)))
        self.client=SiliconFlowClient(APIConfig(model='test-model',api_key='test-placeholder'),self.opener)
        self.session=MusicSession(self.client)
    def test_compose_and_multiturn_tempo(self):
        self.session.ask('compose'); self.assertEqual(self.session.score,SCORE)
        self.opener.plan=dict(action='tempo',reply='slower',bpm=60)
        self.session.ask('slower')
        self.assertEqual(self.session.score['bpm'],60)
        self.assertEqual(len(self.opener.requests[-1]['messages']),4)
    def test_invalid_score_preserves_previous(self):
        self.session.ask('compose'); old=copy.deepcopy(self.session.score)
        self.opener.plan['score']['events'][0]['note']=1
        with self.assertRaises(ValueError): self.session.ask('modify')
        self.assertEqual(self.session.score,old)
        self.assertEqual(len(self.session.history),2)
    def test_tempo_without_score(self):
        self.opener.plan=dict(action='tempo',reply='ok',bpm=90)
        with self.assertRaises(ValueError): self.session.ask('faster')
    def test_unsupported_action(self):
        self.opener.plan=dict(action='search',reply='search')
        with self.assertRaises(ValueError): self.session.ask('search')
    def test_malformed_json(self):
        self.opener.plan='not an action object'
        with self.assertRaises(ValueError): self.session.ask('compose')
if __name__=='__main__': unittest.main()
