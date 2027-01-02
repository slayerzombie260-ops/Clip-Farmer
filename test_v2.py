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


import os, tempfile, contextlib, subprocess
from pathlib import Path
from farmer import operations, uploads, pipeline, tiktok, notifier

class Integration(unittest.TestCase):
    def setUp(self):
        stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.chdir(stack.enter_context(tempfile.TemporaryDirectory())))
        self.path=Path('clips/test/sample.mp4')
        self.path.parent.mkdir(parents=True)
        self.path.touch()
        self.cfg=dict(channels=[{'name':'Test'}],out_dir='clips',work_dir='work',tiktok={'enabled':True})
        stack.enter_context(patch.object(notifier,'notify_tiktok'))
        stack.enter_context(patch.object(uploads,'get_service'))
        stack.enter_context(patch.object(pipeline,'backfill_queue'))
        self.youtube=stack.enter_context(patch.object(uploads,'upload_short',return_value='https://youtu.be/example'))
        self.tt=stack.enter_context(patch.object(tiktok,'post_video',side_effect=RuntimeError('offline')))

    def test_draft_recovery(self):
        uploads.release_one({},self.cfg,force=True)
        ledger=e.load('upload_state')
        self.assertIn(str(self.path),ledger['_drafts'])
        ledger['_drafts'][str(self.path)]['retry']=0
        e.store('upload_state',ledger)
        self.tt.side_effect=None
        uploads.release_one({},self.cfg,force=True)
        self.youtube.assert_called_once()
        self.assertEqual(e.load('upload_state')['_drafts'],{})

    def test_empty_after_backfill(self):
        e.store('upload_state',{'_deferred':{str(self.path):uploads._ts().isoformat()}})
        uploads.release_one({},self.cfg,force=True)
        self.youtube.assert_not_called()

    @patch.dict(os.environ,GITHUB_RUN_ID='42',GITHUB_RUN_ATTEMPT='1',GITHUB_OUTPUT='output')
    def test_media_and_snapshot(self):
        subprocess.run(['ffmpeg','-loglevel','error','-y','-f','lavfi','-i','testsrc2=size=180x320:rate=20','-f','lavfi','-i','sine=frequency=330','-t','3',str(self.path)],check=True)
        e.validate(str(self.path))
        operations.pack()
        self.assertEqual(e.load('queue')['ready'][0]['path'],str(self.path))
        Path('bundle').rename('restore')
        self.path.unlink()
        with patch.object(subprocess,'run'):
            operations.restore()
        self.assertTrue(self.path.exists())

    def test_config_and_yaml(self):
        import yaml
        root=Path(__file__).resolve().parent
        from farmer.config import load_config
        self.assertEqual(load_config()['min_queue'],12)
        for path in (root/'.github/workflows').glob('*.yml'):
            self.assertIn('jobs',yaml.safe_load(path.read_text()))

    def test_framing(self):
        from farmer import render
        src=Path('wide.mp4').resolve()
        subprocess.run(['ffmpeg','-loglevel','error','-y','-f','lavfi','-i','testsrc2=size=640x360:rate=5','-t','1',str(src)],check=True)
        for pos in ((.2,.8),[.2,.7,1.]):
            try:
                render.render_clip(str(src),0,1,str(self.path.resolve()),x_center=pos,loudnorm=False)
            except subprocess.CalledProcessError as exc:
                self.fail(exc.stderr.decode()[-800:])

    def test_watch_id(self):
        self.assertEqual(e.video_id('https://youtube.com/watch?v=abc&feature=shorts'),'abc')
        self.assertEqual(e.video_id('https://youtu.be/abc'),'abc')

    def test_phone_retries(self):
        with patch.object(notifier,'send_ntfy',side_effect=[OSError(),OSError(),None]) as mock,patch('time.sleep'):
            self.assertTrue(notifier.notify({'provider':'ntfy','ntfy':{}},'check'))
            self.assertEqual(mock.call_count,3)

    def test_dashboard_script(self):
        html=(Path(__file__).resolve().parent/'docs/dashboard.html').read_text()
        subprocess.run(['node','--check'],input=html.split('<script>')[1].split('</script>')[0],text=True,check=True)
