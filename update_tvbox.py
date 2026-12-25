#!/usr/bin/env python3
# 定时扫三站：江江多仓展开 + shenzjd + 12yue，去重写 多仓展开聚合.json
import json, re, sys, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

UA = {'User-Agent': 'Mozilla/5.0 (Linux; Android 10)'}
OKUA = {'User-Agent': 'okhttp/3.12.0'}
OUT = '多仓展开聚合.json'
EPG = 'http://epg.112114.xyz/?ch={name}&date={date}'
LOGO = 'https://epg.112114.xyz/logo/{name}.png'

def fetch(url, timeout=12, limit=3000000, headers=UA, retries=1):
    best = ''
    for _ in range(retries):
        try:
            req = urllib.request.Request(urllib.parse.quote(url, safe=':/?&=%#@!$&\'()*+,;~.-_'), headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                chunks, total = [], 0
                while total < limit:
                    c = r.read(min(65536, limit - total))
                    if not c:
                        break
                    chunks.append(c); total += len(c)
                text = b''.join(chunks).decode('utf-8', 'ignore')
            if len(text) > len(best):
                best = text
        except Exception:
            if best:
                break
            if retries == 1:
                raise
    if not best and retries > 1:
        raise IOError('fetch failed ' + url)
    return best

def parse_json(text):
    text = text.strip().lstrip('\ufeff')
    for t in (text, re.sub(r'(?m)^\s*//.*$', '', text)):
        try:
            return json.loads(t)
        except Exception:
            pass
    return None

def expand(entry, depth, visited):
    """多仓展开：拿到 urls 就换成内层，拿不到保留原入口。"""
    url = entry['url'].strip()
    if depth > 2 or url in visited:
        return [entry]
    visited.add(url)
    try:
        data = parse_json(fetch(url, timeout=10, headers=OKUA, retries=2))
    except Exception:
        return [entry]
    if not isinstance(data, dict):
        return [entry]
    raw = data.get('urls') or data.get('storeHouse') or []
    if not isinstance(raw, list) or not raw:
        return [entry]
    inner = []
    for x in raw:
        if isinstance(x, dict):
            u = x.get('url') or x.get('sourceUrl')
            if u:
                inner.append({'name': str(x.get('name') or x.get('sourceName') or u).strip(), 'url': str(u).strip()})
    if not inner:
        return [entry]
    if depth == 2:
        return inner
    # 内层再展开一层（嵌套多仓），并发拉取限时
    with ThreadPoolExecutor(max_workers=16) as ex:
        parts = list(ex.map(lambda e: expand(e, depth + 1, set(visited)), inner))
    out = []
    for p in parts:
        out.extend(p)
    return out

def jiang():
    d = json.loads(fetch('https://tv.xn--9swa.com/data.php?f=api', timeout=20, retries=3))
    multi = [{'name': x[0], 'url': x[1]} for x in d.get('multi', []) if len(x) > 1 and x[1]]
    urls = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for part in ex.map(lambda e: expand(e, 1, set()), multi):
            urls.extend(part)
    lives = []
    for k in ('live', 'liveplat', 'livecm', 'livedx', 'livelu'):
        lives += [{'name': x[0], 'url': x[1]} for x in d.get(k, []) if len(x) > 1 and x[1]]
    print('jiang multi', len(multi), 'expanded urls', len(urls), 'lives', len(lives))
    return urls, lives

def shenzjd():
    h = fetch('https://tvbox.shenzjd.com/', timeout=20, limit=5000000, retries=3)
    cards = [(m.start(), m.group(1), m.group(2)) for m in re.finditer(
        r'nameLink" href="/source/\d+">([^<]+)</a>.*?__url" title="点击复制">([^<]+)</button>', h, re.S)]
    m = re.search(r'<h2[^>]*>[^<]*直播源', h)
    live_at = m.start() if m else -1
    m = re.search(r'<h2[^>]*>[^<]*盒子软件下载', h)
    soft_at = m.start() if m else -1
    if live_at < 0:
        live_at = len(h)
    if soft_at < 0:
        soft_at = len(h)
    urls = [{'name': n, 'url': u} for pos, n, u in cards if pos < live_at]
    lives = [{'name': n, 'url': u} for pos, n, u in cards if live_at < pos < soft_at]
    print('shenzjd urls', len(urls), 'lives', len(lives))
    return urls, lives

def yue12():
    urls, lives = [], []
    for line in fetch('https://0.12yue.de5.net/list.txt', timeout=20, retries=3).splitlines():
        p = line.strip().split('|')
        if len(p) >= 4 and p[3].startswith('http'):
            urls.append({'name': re.sub(r'\.json$', '', p[0]), 'url': p[3]})
    for line in fetch('https://0.12yue.de5.net/livelist.txt', timeout=20, retries=8).splitlines():
        p = line.strip().split('|')
        if len(p) >= 4 and p[3].startswith('http'):
            lives.append({'name': re.sub(r'\.(m3u|txt)$', '', p[0]), 'url': p[3]})
    print('12yue urls', len(urls), 'lives', len(lives))
    return urls, lives

def dedupe(items):
    seen, out = set(), []
    for x in items:
        u = x['url'].strip()
        if u and u not in seen:
            seen.add(u)
            out.append({'name': x['name'].strip() or u, 'url': u})
    return out

def main():
    urls, lives = [], []
    for fn in (jiang, shenzjd, yue12):
        try:
            u, l = fn()
            urls += u
            lives += l
        except Exception as e:
            print(fn.__name__, 'FAILED', e)
    urls = dedupe(urls)
    lives = [{'name': x['name'], 'type': 0, 'url': x['url'], 'epg': EPG, 'logo': LOGO}
             for x in dedupe(lives)]
    print('total urls', len(urls), 'lives', len(lives))
    # 防站挂把文件扫空
    if len(urls) < 100 or len(lives) < 50:
        print('too few, abort')
        sys.exit(1)
    try:
        old = json.load(open(OUT, encoding='utf-8'))
        if len(urls) < len(old.get('urls', [])) * 0.5:
            print('urls dropped >50%, abort')
            sys.exit(1)
    except FileNotFoundError:
        pass
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump({'urls': urls, 'lives': lives}, f, ensure_ascii=False, indent=1)
    print('written', OUT)

if __name__ == '__main__':
    main()
