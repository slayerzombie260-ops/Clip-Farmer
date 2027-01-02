import unittest
from unittest.mock import patch
from farmer import engine as e


class Policy(unittest.TestCase):
    def test_utc_retry(self):
        key='clips/a/1.mp4'
        ts='2027-01-01T10:01:00'
        state={'_deferred':{key:ts}}
        self.assertFalse(e.eligible(key,state,e.epoch(ts)+172799))
        self.assertTrue(e.eligible(key,state,e.epoch(ts)+172800))
        state[key]='uploaded'
        self.assertFalse(e.eligible(key,state,e.epoch(ts)+172801))

    def test_rejected(self):
        self.assertFalse(e.eligible('a',{'_reject':['a']},0))

    def test_moment(self):
        q=dict(creator='CaseOh', title='CaseOh breaks gaming chair')
        self.assertEqual(e.match(q,'CaseOh reacts'),0)
        self.assertGreater(e.match(q,'oops','my gaming chair'),.5)

    def test_missing(self):
        self.assertIsNone(e.performance([0,0,0,0,0,0]))
        self.assertIsNone(e.performance([100,None,1,1,1,1]))
        self.assertEqual(e.performance([100000,135,1000,3000,3000,9000]),100)

    def test_speech_timing(self):
        hl={'start':100,'end':125}
        words=[dict(start=i,end=i+.5,word='Hi') for i in range(5,16)]
        result=e.trim(hl,words)
        self.assertEqual(hl['start']+result[0]['start'],105)
        self.assertLess(hl['end'],125)

    @patch('farmer.engine.load',return_value={})
    def test_rotation(self,_):
        state={'clips/a/1.mp4':'a','clips/a/2.mp4':'b'}
        paths=['clips/a/3.mp4','clips/b/4.mp4']
        self.assertEqual(e.rank(paths,{},state,str)[0],paths[1])
        state['_approve']=[paths[0]]
        self.assertEqual(e.rank(paths,{},state,str)[0],paths[0])
