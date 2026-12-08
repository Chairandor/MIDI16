"""Optional, explicit API request. Real-time playback never calls an API."""
import json
import urllib.request
from music_core import validate_score

def compose(config_path,notes,request):
    with open(config_path,encoding='utf-8-sig') as f:config=json.load(f)
    key=config.get('api_key','').strip();model=config.get('model','').strip()
    url=config.get('api_url','').strip()
    if not key or not model or not url.startswith('https://'):
        raise ValueError('请先填写 ai_config.json 的 api_key、model 和 https API 地址')
    specification={
      'task':'Compose an original, easy monophonic melody. Return ONLY a JSON object.',
      'request':request,'available_midi_notes':sorted(set(notes)),
      'constraints':'Exactly four bars, 4/4, 16 beats total; BPM integer 40..160; '
       'events sorted and not overlapping; beat/duration on 0.25 beat grid; '
       'last note ends at beat 16. Only use available_midi_notes. No prose or code fences.',
      'schema':{'title':'string','bpm':80,'bars':4,'beats_per_bar':4,
                'events':[{'note':60,'beat':0,'duration_beats':1,'velocity':90}]}}
    body=json.dumps({'model':model,'messages':[{'role':'user','content':json.dumps(specification,ensure_ascii=False)}],
                     'temperature':0.7},ensure_ascii=False).encode()
    req=urllib.request.Request(url,data=body,headers={
      'Content-Type':'application/json','Authorization':'Bearer '+key},method='POST')
    with urllib.request.urlopen(req,timeout=45) as response:
        result=json.loads(response.read(1024*1024))
    text=result['choices'][0]['message']['content'].strip()
    if text.startswith('```'):
        text='\n'.join(text.splitlines()[1:-1])
    return validate_score(json.loads(text),notes)
