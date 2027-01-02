"""Selection, timing and release policy. All timestamps are UTC."""
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time


def load(name):
    path = Path('work', name+'.json')
    return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}


def store(name, data):
    path = Path('work', name+'.json')
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2), encoding='utf8')
    tmp.replace(path)


def epoch(s):
    stamp = dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    if not stamp.tzinfo:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.timestamp()


def tokens(text):
    return set(re.findall('[a-z0-9]{3,}',text.lower())) - set(
        'this that with his her when after what shorts clips clip reacts reaction twitch streamer from the and for was has gets just viral'.split())


def match(q, title, transcript=''):
    target = tokens(q['title']) - tokens(q['creator'])
    overlap = target & tokens(title+' '+transcript)
    return len(overlap)/max(1,len(target)) if len(overlap)>=2 else 0


def record(cfg, creator, clip, hl, words):
    from . import radar
    data = radar._load_queue(cfg)
    text = ' '.join(w['word'] for w in words)
    for q in data['queue'][:]:
        if q['creator'] != creator or match(q,clip['title'],text)<.5:
            continue
        if clip.get('created') and abs(epoch(clip['created'])-q['published'])>96*3600:
            continue
        clip['trend'] = q['video_id']
        clip['velocity'] = q['views']/max(1,(time.time()-q['published'])/3600)
        data['queue'].remove(q)
        radar._save_queue(cfg,data)
        break
    clip['duration'] = round(hl['end']-hl['start'],1)
    clip['staged'] = time.time()


def trim(hl, words):
    if len(words)<4:
        return words
    length = hl['end']-hl['start']
    start = max(0, words[0]['start']-.25)
    end = min(length, words[-1]['end']+.65)
    # Keep setup and payoff in the same sentence group.
    cuts = [i for i in range(1,len(words)) if words[i]['start']-words[i-1]['end']>1.6]
    if length>25 and cuts:
        blocks = [words[a:b] for a,b in zip([0]+cuts,cuts+[len(words)])]
        def quality(b):
            text = ' '.join(w['word'] for w in b)
            return 4*len(re.findall('[!?]',text))+len(tokens(text))
        best = max(blocks,key=quality)
        if best[-1]['end']-best[0]['start']>=8:
            start,end = max(0,best[0]['start']-.3),min(length,best[-1]['end']+.7)
    if end-start<8:
        return words
    hl['end'] = hl['start']+end
    hl['start'] += start
    return [dict(w,start=w['start']-start,end=w['end']-start) for w in words if start<=w['start']<end]


def validate(path):
    probe = subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',path],timeout=30)
    data = json.loads(probe)
    streams = {s['codec_type']:s for s in data['streams']}
    v = streams['video']
    if 'audio' not in streams or v['height']<=v['width'] or float(data['format']['duration'])<2:
        raise ValueError('Invalid vertical render')
    check = subprocess.run(['ffmpeg','-v','info','-xerror','-i',path,'-af','volumedetect','-f','null','-'],capture_output=True,timeout=100,check=True)
    level = re.search(rb'max_volume: ([-.0-9]+) dB',check.stderr)
    if not level or float(level[1]) < -45:
        raise ValueError('Missing or silent audio')


def eligible(key, ledger, now):
    if key in ledger or key in ledger.get('_reject',[]):
        return False
    stamp = ledger.get('_deferred',{}).get(key)
    return not stamp or now-epoch(stamp)>=48*3600


def performance(row):
    views,retention,subs,shares,comments,likes = row
    if not views or retention is None:
        return None
    return round(30*min(retention/100,1)+25*min(math.log10(views+1)/5,1)+sum(
        w*min(1,max(0,n)/views/rate) for w,n,rate in zip((15,10,10,10),(subs,shares,comments,likes),(.01,.02,.02,.08))),1)


def video_id(url):
    from urllib.parse import urlparse,parse_qs
    parsed=urlparse(url)
    return parse_qs(parsed.query).get('v',[parsed.path.rstrip('/').split('/')[-1]])[0]


def rank(paths, meta, ledger, key):
    stats = load('scores')
    history = [k for k in ledger if k.endswith('.mp4')]
    recent = [Path(k).parent.name for k in history[-2:]]
    features=ledger.get('_features',{})
    def score(path):
        k = key(path)
        c = Path(k).parent.name
        item = meta.get(k,{})
        age = max(0,(time.time()-item.get('staged',time.time()))/3600)
        source_age = max(1,(time.time()-epoch(item['created']))/3600) if item.get('created') else age+24
        velocity = max(item.get('velocity',0),(item.get('views') or 0)/source_age)
        samples = [stats[video_id(ledger[h])] for h in history if Path(h).parent.name==c and video_id(ledger[h]) in stats]
        learned = (sum(samples)+150)/(len(samples)+3)
        # Smooth sparse creator, game, length, hook and local slot observations.
        slot=dt.datetime.now(__import__('zoneinfo').ZoneInfo('America/Boise')).hour//6
        proposed=[item.get('game'),int(item.get('duration') or 0)//10,bool(item.get('hooks')),slot]
        for i,feature in enumerate(proposed):
            subset=[stats[v] for v,row in features.items() if v in stats and row[i]==feature]
            if subset:
                learned=.8*learned+.2*(sum(subset)+150)/(len(subset)+3)
        interest = 10*bool(item.get('hooks'))+5*bool(item.get('collab'))+5*bool(item.get('trend'))
        value = 30*min(1,math.log10(1+velocity)/4)+.25*learned+interest+15/(1+source_age/48)+10*(c not in recent)
        item['score'] = round(value)
        return (k in ledger.get('_approve',[]),recent!=[c,c],-len(samples) if len(history)%5==4 else 0,value)
    return sorted(paths,key=score,reverse=True)
