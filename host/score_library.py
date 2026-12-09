"""Real local/Mutopia retrieval and a bounded MIDI-to-pad teaching adapter."""
import io
import json
import math
import re
import time
import unicodedata
import urllib.request
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from music_core import note_name
from score_model import load_score, validate_score

ORIGIN = 'https://www.mutopiaproject.org'
ALIASES = {'小星星': 'Twinkle Twinkle Little Star', '两只老虎': 'Frere Jacques',
           '欢乐颂': 'Ode to Joy', '致爱丽丝': 'Fur Elise', '卡农': 'Canon',
           '生日快乐': 'Happy Birthday', '铃儿响叮当': 'Jingle Bells'}

def normal(text):
    text = unicodedata.normalize('NFKD', str(text)).lower()
    return ''.join(c for c in text if c.isalnum() and not unicodedata.combining(c))

@dataclass(frozen=True)
class Candidate:
    id: str
    title: str
    composer: str = ''
    instrument: str = ''
    source_url: str = ''
    provider: str = 'Mutopia'

class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows = []; self.row = []; self.cell = None; self.links = []
    def handle_starttag(self, tag, attrs):
        if tag == 'tr': self.row = []
        if tag == 'td': self.cell = []; self.links = []
        if tag == 'a' and self.cell is not None:
            self.links.append(dict(attrs).get('href', ''))
    def handle_data(self, text):
        if self.cell is not None: self.cell.append(text)
    def handle_endtag(self, tag):
        if tag == 'td' and self.cell is not None:
            self.row.append((' '.join(''.join(self.cell).split()), self.links)); self.cell = None
        if tag == 'tr' and self.row: self.rows.append(self.row); self.row = []

def parse_catalog(html):
    parser = TableParser(); parser.feed(html); result = []
    for row in parser.rows:
        if len(row) < 4: continue
        for href in row[1][1]:
            match = re.fullmatch(r'(?:/?cgibin/)?piece-info\.cgi\?id=(\d+)', href)
            if match:
                ident = match.group(1)
                result.append(Candidate('mutopia:'+ident, row[1][0], row[0][0], row[3][0],
                                        ORIGIN+'/cgibin/piece-info.cgi?id='+ident))
                break
    if not result: raise ValueError('Mutopia 目录页面格式改变，未解析出曲谱条目')
    return result

def checked_url(url):
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname not in ('www.mutopiaproject.org', 'mutopiaproject.org') or p.username or p.password or p.port not in (None, 443):
        raise ValueError('曲谱下载地址不属于 Mutopia HTTPS 来源')
    return url

class SafeScoreRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def download(url, maximum=4*1024*1024):
    req = urllib.request.Request(checked_url(url), headers={'User-Agent': 'FPGA-Music-Classroom/2.0'})
    with urllib.request.build_opener(SafeScoreRedirect()).open(req, timeout=20) as response:
        checked_url(response.url)
        data = response.read(maximum+1)
    if len(data) > maximum: raise ValueError('来源文件过大，已停止下载')
    return data

def detail(html, page_url):
    parser = TableParser(); parser.feed(html)
    midi = None; meta = {}
    for row in parser.rows:
        for text, links in row:
            for href in links:
                if urlsplit(href).path.lower().endswith(('.mid', '.midi')) and midi is None:
                    midi = checked_url(urljoin(page_url, href))
            for label in ('Copyright', 'Maintainer', 'Instrument(s)', 'Source'):
                if text.startswith(label+':'): meta[label] = text[len(label)+1:].strip()[:240]
    if not midi: raise ValueError('该条目没有可下载的 MIDI；可打开来源查看 PDF 或选择其他版本')
    if not meta.get('Copyright'): raise ValueError('来源页面没有可识别的授权说明，未自动下载 MIDI')
    return midi, meta

class ScoreLibrary:
    def __init__(self, root, fetch=download):
        self.root = Path(root); self.fetch = fetch; self.catalog = None
    def local(self):
        return [Candidate('local:twinkle', '小星星 / Twinkle Twinkle Little Star',
                          '传统旋律', '单旋律教学谱', provider='内置教学谱')]
    def search(self, query, online=True):
        query = str(query).strip()[:160]
        if not query: raise ValueError('请提供曲名或作曲家')
        terms = [query] + [english for chinese, english in ALIASES.items() if chinese in query]
        if any(normal(t) in normal(self.local()[0].title) or normal(t) in ('twinkle', '小星星') for t in terms):
            return self.local()
        if not online: return []
        if self.catalog is None:
            cache = self.root/'host'/'.score_cache'/'mutopia_catalog.json'
            try:
                if time.time()-cache.stat().st_mtime < 86400:
                    self.catalog = [Candidate(**v) for v in json.loads(cache.read_text(encoding='utf-8'))]
            except (OSError, ValueError, TypeError): pass
            if not self.catalog:
                self.catalog = parse_catalog(self.fetch(ORIGIN+'/piece-list.html').decode('utf-8'))
                try:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    cache.write_text(json.dumps([asdict(c) for c in self.catalog], ensure_ascii=False), encoding='utf-8')
                except OSError: pass
        matches = []
        for c in self.catalog:
            hay = normal(c.title+' '+c.composer)
            def matches_term(term):
                words=[normal(w) for w in re.findall(r'[^\W_]+',str(term)) if normal(w)]
                return normal(term) in hay or (len(words)>1 and all(w in hay for w in words))
            if any(matches_term(t) for t in terms):
                rank = 0 if any(normal(t) == normal(c.title) for t in terms) else 1
                matches.append((rank, c.title, c))
        return [v[2] for v in sorted(matches, key=lambda x: (x[0], x[1]))[:12]]
    def load(self, candidate, notes, start_bar=1, bars=4, track=-1):
        if candidate.id == 'local:twinkle':
            score = load_score(self.root/'scores'/'twinkle_star.json', notes)
            return score, {'kind': '内置教学谱', 'title': '小星星', 'source_url': '',
                           'license': '传统旋律；本实验手工整理教学版本', 'adaptation': 'C大调，12小节；不是联网检索结果'}
        if not re.fullmatch(r'mutopia:\d+', candidate.id): raise ValueError('无效曲谱条目')
        page = ORIGIN+'/cgibin/piece-info.cgi?id='+candidate.id.split(':')[1]
        midi_url, info = detail(self.fetch(page).decode('utf-8'), page)
        score, changes = midi_to_score(self.fetch(midi_url), notes, candidate.title, start_bar, bars, track)
        return score, {'kind': 'Mutopia 实际检索 / MIDI教学节选', 'title': candidate.title,
                       'source_url': page, 'midi_url': midi_url, 'composer': candidate.composer,
                       'license': info['Copyright'], 'attribution': info.get('Maintainer', ''),
                       'adaptation': changes}

def read_midi(data):
    try:
        import mido
    except ImportError:
        raise ValueError('缺少 mido，请重新运行 host/install_windows.bat') from None
    if len(data) > 4*1024*1024:
        raise ValueError('MIDI 不能超过4MB')
    midi = mido.MidiFile(file=io.BytesIO(data))
    if midi.type == 2 or midi.ticks_per_beat <= 0 or len(midi.tracks) > 128:
        raise ValueError('暂不支持异步或SMPTE时间制MIDI')
    return midi


def midi_bpm_at(tempos, tick):
    tempo = 500000
    for event_tick, value in sorted(tempos, key=lambda event: event[0]):
        if event_tick > tick:
            break
        if value > 0:
            tempo = value
    return round(60000000 / tempo)


def lead_priority(name, pitches):
    preferred = any(word in name.lower() for word in ('melody', 'soprano', 'right', 'voice 1', 'lead vocal'))
    return preferred, sum(pitches) / len(pitches), len(pitches)


def midi_to_score(data, notes, title='导入MIDI', start_bar=1, bars=4, track=-1):
    if type(start_bar) is not int or start_bar < 1 or type(bars) is not int or not 1 <= bars <= 16:
        raise ValueError('起始小节至少为1，节选长度为1~16小节')
    midi = read_midi(data)
    parts = defaultdict(list); names = {}; meters = set(); tempos = []; message_count = 0
    for ti, messages in enumerate(midi.tracks):
        tick = 0; active = defaultdict(deque)
        for m in messages:
            message_count += 1
            if message_count > 200000: raise ValueError('MIDI事件过多')
            tick += m.time
            if m.type == 'track_name': names[ti] = m.name[:80]
            if m.type == 'time_signature': meters.add((m.numerator, m.denominator))
            if m.type == 'set_tempo': tempos.append((tick, m.tempo))
            if m.type == 'note_on' and m.velocity and m.channel != 9:
                active[(m.channel, m.note)].append((tick, m.velocity))
            elif m.type in ('note_on', 'note_off') and m.channel != 9:
                stack = active[(m.channel, m.note)]
                if stack:
                    onset, velocity = stack.popleft()
                    if tick > onset: parts[(ti, m.channel)].append((onset, tick, m.note, velocity))
    if meters and not meters.issubset({(4, 4), (2, 4)}):
        raise ValueError('该MIDI含非4/4或2/4拍；当前教学器暂不自动转换3/4、6/8或变拍谱')
    begin = (start_bar-1)*4; limit = begin+bars*4; unit = midi.ticks_per_beat
    eligible = {k: [e for e in v if e[1]/unit > begin and e[0]/unit < limit]
                for k, v in parts.items() if track == -1 or k[0] == track}
    eligible = {k: v for k, v in eligible.items() if v}
    if not eligible: raise ValueError('所选小节或音轨没有旋律音符，请调整起始小节/音轨')
    chosen = max(eligible, key=lambda key: lead_priority(names.get(key[0], ''),
                                                         [event[2] for event in eligible[key]]))
    events = eligible[chosen]
    # Skyline reduction: lower accompaniment must not interrupt a sustained higher note.
    timeline = defaultdict(list); quantized = {}
    for ident,(onset, end, note, velocity) in enumerate(events):
        beat = max(0, round((onset/unit-begin)*4)/4)
        finish = min(bars*4, round((end/unit-begin)*4)/4)
        if beat >= bars*4 or finish <= beat: continue
        quantized[ident] = (note,velocity,beat)
        timeline[beat].append((True,ident));timeline[finish].append((False,ident))
    boundaries=sorted(timeline);active=set();clean=[];last_ident=None
    for i,beat in enumerate(boundaries[:-1]):
        for on,ident in sorted(timeline[beat]):
            if on:active.add(ident)
            else:active.discard(ident)
        if not active:last_ident=None;continue
        ident=max(active,key=lambda n:(quantized[n][0],quantized[n][2],n))
        note,velocity,onset=quantized[ident];duration=boundaries[i+1]-beat
        if clean and last_ident==ident and abs(clean[-1]['beat']+clean[-1]['duration_beats']-beat)<1e-6:
            clean[-1]['duration_beats']+=duration
        else:clean.append({'note':note,'beat':beat,'duration_beats':duration,'velocity':velocity})
        last_ident=ident
    if not clean: raise ValueError('时值量化后没有可演奏音符')
    if len(clean) > 64: raise ValueError('该节选超过64个音符，请缩短节选长度')
    shifts = [s for s in range(-36, 37) if all(e['note']+s in notes for e in clean)]
    if not shifts:
        pitches = ', '.join(note_name(n) for n in sorted({e['note'] for e in clean}))
        raise ValueError('该旋律无法仅通过整体移调适配当前旋律 Pad。请换曲或缩短节选。原谱音符：'+pitches)
    shift = min(shifts, key=lambda s: (abs(s), s))
    for e in clean: e['note'] += shift
    end = clean[-1]['beat']+clean[-1]['duration_beats']; actual_bars = max(1, math.ceil(end/4))
    first_note = max(begin * unit, min(event[0] for event in events))
    raw_bpm = midi_bpm_at(tempos, first_note)
    bpm = min(160, max(40, raw_bpm))
    score = {'title': title[:55]+' · 教学节选', 'bpm': bpm, 'bars': actual_bars,
             'beats_per_bar': 4, 'events': clean, 'ending_rest_beats': actual_bars*4-end}
    changes = f'原谱第{start_bar}小节起，节选{actual_bars}个4拍小节；音轨{chosen[0]} / 通道{chosen[1]+1}（{names.get(chosen[0], "自动选择")}）；整体移调{shift:+d}半音；多声部取最高持续音，时值量化到1/4拍；恒速{bpm}BPM'
    if (2, 4) in meters: changes += '；原2/4按4拍合并分组'
    if len({tempo for _, tempo in tempos}) > 1: changes += '；变速已简化为节选首音处的速度'
    if bpm != raw_bpm: changes += f'（原速度{raw_bpm}BPM）'
    return validate_score(score, notes), changes
