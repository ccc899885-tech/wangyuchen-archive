#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 B 站「她的公演 cut」的分 P unit 曲目并入曲目库 site/js/songs.js（**幂等，只加不删**）

背景：曲目库 songs.js 原本由 /tmp/gen_songs_js.py 一次性灌入（xlsx 真曲目清单 + 微博应援会
+ 站长给的 Chzhnh cut 分P表 406 条）。它不会自己更新 —— 之后 UP 新传的 cut（含他在 2026-09
陆续补传的 2022 老档）都进不了曲目。本脚本补上这条增量通道。

数据分层：
  scripts/cut-units.json   本次及以后解析出来的 unit 清单（仓库内的**源数据**，可累积、可人工改）
                           字段：[{bvid, p, d, occ, song, type}]
  scripts/cut-units-scanned.json  已扫过分 P 的 BV 清单（避免重复请求；换 `--all` 可全量重扫）
  site/js/songs.js         站点曲目库（生成物，本脚本只做**增量合并**）
  site/data/archive.js     日期 → 场次 liveId 的唯一真相（🔴 不是 performances.json：
                           performances.json 缺 2022-10-21 这类场次，只看它会误判「没这一场」）

用法：
  python3 scripts/sync-cut-units.py --fetch [--only=BV1fRhD6xEvc] [--all]
      从 site/data/bili-videos.json 取 UP「Chzhnh」投稿里她的「公演cut / 云公演」，
      逐个调 B 站分 P 接口 https://api.bilibili.com/x/player/pagelist?bvid=... 解析 unit，
      追加进 scripts/cut-units.json（按 bvid+p 去重）。默认**只处理新的**（cut-units.json 里没有的 BV）；
      --all 强制全部重扫。
  python3 scripts/sync-cut-units.py [--dry] [--target=demo|prod]
      合并进曲目库 → 写 site/js/songs.js 与 dist/js/songs.js → 给 index.html 的 songs.js?v= 升版本号。
      --dry 只打印将新增的「场次 → 曲目」，不写任何文件。

合并规则（与 /tmp/gen_songs_js.py 保持一致，避免同一首歌出两个名字）：
  - 类型前缀 `unit:` `助演:` `MVP舞台:` `生日表演:` … 一律剥掉只留曲名
  - `游戏环节` `MC` `开场读须知` `全程` `返场` 这类不是曲目，丢弃
  - 括号里是成员名 / 场合注释，剥掉
  - 新曲名先和已有 198 首做「规范化 + 最长公共子串」匹配，命中就归到老名字下
  - 找不到对应公演场次的日期不动声色跳过（打印出来），不产生假数据
"""
import json, os, re, sys, time, urllib.request, datetime, shutil, argparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNITS = os.path.join(ROOT, 'scripts', 'cut-units.json')
# 「已经扫过分 P 的 BV」清单。存在的意义：把历史上那 133 条老 cut 标记为「已看过」，
# 免得第一次接 CI 就把几百首歌一次性灌进曲目库（没人工核对过的新Project／脏写法会污染曲目）。
# 想补老账就用 `--all`（会忽略这个清单，全量重扫）。
SCANNED = os.path.join(ROOT, 'scripts', 'cut-units-scanned.json')
VIDEOS = os.path.join(ROOT, 'site', 'data', 'bili-videos.json')
# 第二个源：她本人的应援号「GNZ48王语晨的甜橙小铺」（scripts/fetch-orange-shop.mjs 每日更新，已按曲目口径过滤）。
# 之前只扫 Chzhnh，甜橙小铺自己的公演 cut（标题同样带日期 + 分 P）完全没进过这条通道。
ORANGE = os.path.join(ROOT, 'scripts', 'orange-shop.json')
# 第三个源：应援会「甜橙小铺」在微博发的【公演cut】（scripts/fetch-weibo-cuts.mjs 抓取）。
# 每条就是一首歌（标题里《曲名》），场次 liveId 抓取时已挂好 ⇒ 直接转成 unit 进曲目库。
PERFCUTS = os.path.join(ROOT, 'site', 'data', 'performance-cuts.js')
# 待定清单：新出现的曲名没匹配上已有 201 首 → **不直接建新歌**，写这里等站长确认
# （站长 2026-09-27 定：「能匹配的自动生成，不能匹配的有问题的放清单让我确认」）。
PENDING = os.path.join(ROOT, 'scripts', 'song-pending.json')
# 别名表：{"原始写法": "规范曲名"}。站长确认后由人工写入（也可指向一个全新的曲名 ⇒ 确认即建新歌）。
ALIASES = os.path.join(ROOT, 'scripts', 'song-aliases.json')
ARCHIVE = os.path.join(ROOT, 'site', 'data', 'archive.js')
SONGS_SITE = os.path.join(ROOT, 'site', 'js', 'songs.js')
SONGS_DIST = os.path.join(ROOT, 'dist', 'js', 'songs.js')
INDEX_SITE = os.path.join(ROOT, 'site', 'index.html')
INDEX_DIST = os.path.join(ROOT, 'dist', 'index.html')

CH_MID = '358477444'                       # UP「Chzhnh」
# 🔴 别只认「公演cut」：UP 会写成 `…公演-cut`（2026-12-31《今天今天星闪闪》就是，带连字符），
#    少一个 `[\s\-–—]*` 整条 cut 在 load_sources 就被滤掉、连扫都不扫 ⇒ 那场永远没有 unit。
KEEP = re.compile(r'公演[\s\-–—]*cut|云公演', re.I)
HER = re.compile(r'王语晨')

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'


def bj(ms, fmt='%Y-%m-%d %H:%M'):
    return (datetime.datetime.fromtimestamp(int(ms) / 1000, datetime.UTC)
            + datetime.timedelta(hours=8)).strftime(fmt)


# ---------------------------------------------------------------- 分 P 解析
# 🔴 分 P 名 ≠ 曲目：UP 会把「自我介绍 / 生日环节 / MC / 抽奖」这类也标成 unit:xxx，
#    抽出来得进曲目库就得逐个人工核对 ⇒ 这些明显是「环节」的一律丢。
#    ⚠️ 这正是历史 133 条老 cut 不自动全量灌的原因（实测第一条就抽出「90秒认识新宝宝」——那是新成员介绍环节）。
#    2027-01-02 补：公演收尾的「今日之星 / 公布成绩 / 击掌」是环节不是曲目（BV1AfSJzuEdm P5、
#    BV1rn2vzBEZQ P5 都被抽成曲名进待定清单），一并丢。
BAD_PART = re.compile(r'环节|读信|^生日|全程|返场|^MC|【|^\d{6,}'
                      r'|今日之星|击掌|公布成绩'
                      r'|认识新宝宝|自我介绍|新宝宝|生日祝福|生日信|生日蛋糕'
                      r'|感言|致辞|寄语|发言|抽奖|连线|问答|投稿|回顾|花絮|片头|片尾|预告|工作人员', re.I)
# 类型前缀：`unit:糖` → 糖（与已有 406 条同口径）
# 🔴 分隔符必须**可选**：Chzhnh 有一部分分 P 直接写 `unit米迦勒`（没冒号），
#    剥不掉就会以「unit米迦勒」这种脏名字进曲目库，跟已有的「米迦勒」变成两首歌。
# 🔴 `unit` 后面还可能带序号：甜橙小铺的分 P 写 `unit2《过敏》`、`unit3《某某》`，
#    正则不加 `\d*` 会剥成「2过敏」这种脏名字 —— 实测它真的进了曲目库才发现（2026-09-27）。
PREFIX_RE = re.compile(r'^(大歌|unit\d*|乐曜曲|助演|前座曲|才艺表演|MVP舞台|两分半|生日表演)\s*[:：·\-\s]*', re.I)


def part_to_songs(part):
    """分 P 标题 → 曲目列表（0 首表示这条不是曲目）"""
    n = re.sub(r'[\u2019\u2018\u00b4\u0301\u0060]', "'", str(part or '').strip())
    n = re.sub(r'[《》]', '', n)
    n = re.sub(r'[（(][^）)]*[）)]', '', n)          # 剥括号（成员名 / 场合注释）
    n = PREFIX_RE.sub('', n.strip())                 # 剥 `unit:` 这类前缀
    n = n.strip().strip('：:·-— ').strip()
    if not n or BAD_PART.search(n):
        return []
    out = []
    for seg in re.split(r'[&+＋、/]', n):            # 「不放手&不负众望」是两首
        p = seg.strip()
        if not p or BAD_PART.search(p):
            continue
        # 纯 ASCII 的曲名统一大写（站长 2026-09-26 要求）
        out.append((p.upper() if re.fullmatch(r"[0-9A-Za-z\s'´`\-\.&/]+", p) else p))
    return out


BAN_CODES = (-412, -352, -799)   # B站 风控三兄弟：request was banned / 风控校验失败 / 请求过于频繁


def _open_json(req, proxies, timeout=25):
    op = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return json.loads(op.open(req, timeout=timeout).read().decode('utf-8'))


def http_json(url, referer):
    """取 B站 JSON。

    🔴 先直连，撞风控（-412/-352/-799）或网络异常时**再用 SCRAPE_PROXY 兜底**。
       GitHub Actions 是数据中心 IP，分P 接口虽然比空间接口宽松，但一样会被 -412；
       没有这层兜底，「只看这首」的自动补全到 CI 里就会稳定抓 0 条（2026-10-15 加）。
    """
    req = urllib.request.Request(url, headers={
        'User-Agent': UA, 'Referer': referer, 'Origin': 'https://www.bilibili.com',
        'Accept': 'application/json, text/plain, */*'})
    if os.environ.get('NO_PROXY'):
        req = urllib.request.Request(url, headers=dict(req.headers))
    err = None
    try:
        d = _open_json(req, {})
        if isinstance(d, dict) and d.get('code') in BAN_CODES:
            err = 'code=%s %s' % (d.get('code'), d.get('message'))
        else:
            return d
    except Exception as e:
        err = e
    proxy = (os.environ.get('SCRAPE_PROXY') or '').split(',')[0].strip()
    if proxy:
        try:
            return _open_json(req, {'http': proxy, 'https': proxy}, timeout=30)
        except Exception as e2:
            print('   ! 代理兜底也失败 %s: %s' % (url, e2))
    print('   ! 请求失败 %s: %s' % (url, err))
    return None


def load_perf_cuts():
    """微博「公演cut」→ unit 清单。每条微博就是一首歌（标题里《曲名》），
    场次 liveId 由 fetch-weibo-cuts.mjs 抓取时挂好；MC 环节（song=MC1 这类）不是曲目，丢掉。"""
    out = []
    if not os.path.exists(PERFCUTS):
        return out
    try:
        s = open(PERFCUTS, encoding='utf-8').read()
        d = json.loads(s[s.index('{'):s.rindex('}') + 1])
    except Exception as e:
        print('  ! %s 解析失败：%s' % (os.path.basename(PERFCUTS), e))
        return out
    for c in d.get('cuts') or []:
        song = (c.get('song') or '').strip()
        if not song or re.match(r'^MC\s*\d', song, re.I):
            continue
        out.append({'bvid': '', 'p': 0, 'd': c.get('date') or '', 'occ': '',
                    'song': song, 'type': 'unit', 'src': '微博',
                    'lid': str(c.get('liveId') or ''), 'mblogid': c.get('mblogid') or ''})
    return out


def load_sources():
    """两个源合并：Chzhnh（站点抓取产物）+ 甜橙小铺（本仓库维护的清单）。
    口径一致，都只收「她的 + 标题里有公演cut/云公演」。"""
    out = []
    if os.path.exists(VIDEOS):
        vids = json.load(open(VIDEOS, encoding='utf-8'))['videos']
        for v in vids:
            t = v.get('title') or ''
            mid = str(v.get('mid') or (v.get('owner') or {}).get('mid') or '')
            if mid == CH_MID and HER.search(t) and KEEP.search(t):
                out.append((v.get('bvid') or '', t, 'Chzhnh'))
    if os.path.exists(ORANGE):
        for v in json.load(open(ORANGE, encoding='utf-8')):
            t = v.get('title') or ''
            if v.get('bvid') and HER.search(t) and KEEP.search(t):
                out.append((v['bvid'], t, '甜橙小铺'))
    return out


# 🔴 日期要同时认 8 位（20231217）和 6 位（230501 → 2023-05-01）：
#    甜橙小铺的 VR Focus / 公演cut 标题多写 6 位，只认 8 位会整类解析不出日期 ⇒ merge 时找不到场次被静默跳掉。
def day_of_title(title):
    m = re.search(r'(20\d{2})(\d{2})(\d{2})', title)
    if m:
        y, mo, d = m.groups()
    else:
        m = re.search(r'(?<![0-9])(2[2-9])(\d{2})(\d{2})(?![0-9])', title)
        if not m:
            return ''
        yy, mo, d = m.groups()
        y = '20' + yy
    if not (2022 <= int(y) <= 2100 and 1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
        return ''
    return '%s-%s-%s' % (y, mo, d)


def fetch(args):
    mine = load_sources()
    for src in sorted(set(s for _, _, s in mine)):
        print('%s 的「公演cut / 云公演」共 %d 条' % (src, sum(1 for x in mine if x[2] == src)))
    if not mine:
        print('⚠️ 两个源都没取到她的公演 cut，检查 %s / %s' % (os.path.basename(VIDEOS), os.path.basename(ORANGE)))

    old = json.load(open(UNITS, encoding='utf-8')) if os.path.exists(UNITS) else []
    scanned = set(json.load(open(SCANNED, encoding='utf-8'))) if os.path.exists(SCANNED) else set()
    seen = {(u.get('bvid'), str(u.get('p'))) for u in old}
    known_bv = {u.get('bvid') for u in old}

    # 微博「公演cut」：不需要调分 P 接口（一条 = 一首），按 (场次, 曲名) 去重直接并入
    wb = load_perf_cuts()
    if wb:
        wb_seen = {(u.get('lid'), u.get('song')) for u in old if u.get('src') == '微博'}
        wb_add = []
        for u in wb:
            k = (u.get('lid'), u.get('song'))
            if k in wb_seen:
                continue
            wb_seen.add(k)
            old.append(u)
            wb_add.append(u)
        print('微博「公演cut」%d 条 → 新增 %d 条 unit' % (len(wb), len(wb_add)))
        for u in wb_add[:10]:
            print('    %s 《%s》 %s' % (u['d'], u['song'], (u.get('mblogid') or '')))
    else:
        print('  ! %s 里没有可用的「公演cut」（先跑 node scripts/fetch-weibo-cuts.mjs）'
              % os.path.basename(PERFCUTS))

    todo = []
    for bv, title, src in mine:
        if not bv:
            continue
        if args.only and bv != args.only:
            continue
        if not args.all and (bv in known_bv or bv in scanned):
            continue
        todo.append((bv, title, src))

    print('待扫 %d 条%s' % (len(todo), ('（限定 %s）' % args.only) if args.only else ''))
    added, skipped = [], []
    for i, (bv, title, src) in enumerate(todo, 1):
        day = day_of_title(title)                      # 8 位优先，兼容 6 位（230501）
        url = ('https://api.bilibili.com/x/player/pagelist?bvid=%s&jsonp=jsonp' % bv)
        r = http_json(url, 'https://www.bilibili.com/video/' + bv)
        pages = (r or {}).get('data') or []
        got = 0
        for p in pages:
            for song in part_to_songs(p.get('part')):
                key = (bv, str(p.get('page')))
                if key in seen:
                    continue
                seen.add(key)
                old.append({'bvid': bv, 'p': p.get('page'), 'd': day, 'occ': '',
                            'song': song, 'type': 'unit', 'src': src})
                added.append([day, bv, 'P%s' % p.get('page'), song])
                got += 1
        skipped.append([bv, len(pages), got])
        print('  [%d/%d] %s %s  分P=%d 提取unit=%d' % (i, len(todo), bv, title[:28], len(pages), got))
        scanned.add(bv)                              # 扫过就记下，下次不再白请求
        time.sleep(1.2)                              # 别惹风控

    json.dump(old, open(UNITS, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(sorted(scanned), open(SCANNED, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n新增 %d 条 unit → %s（现共 %d 条）' % (len(added), os.path.basename(UNITS), len(old)))
    for a in added:
        print('   ', a)
    return 0


# ---------------------------------------------------------------- 曲名归一（避免同一首出两个名字）
def norm(s):
    return re.sub(r'[^0-9a-z\u4e00-\u9fff]', '', str(s or '').lower())


def lcs_len(a, b):
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def load_aliases():
    """曲名别名表：{norm(原始写法): 规范曲名}。站长确认过的写法放这里，命中即按规范名入库。"""
    if not os.path.exists(ALIASES):
        return {}
    try:
        raw = json.load(open(ALIASES, encoding='utf-8'))
        # 下划线开头的是注释键（如 "_说明"），不能当别名用
        return {norm(k): v for k, v in raw.items() if v and not str(k).startswith('_')}
    except Exception as e:
        print('  ! %s 解析失败：%s' % (os.path.basename(ALIASES), e))
        return {}


def canon(song, idx, aliases=None):
    """新曲名 → 曲库里的规范名；**认不出来返回 None**（交给待定清单，绝不擅自建新歌）。

    判定顺序（严格从「最确定」到「最不确定」）：
      1. 规范化后完全一致        → 老歌，自动入库
      2. 别名表（站长已确认过）  → 按别名入库（别名也可以指向一个全新曲名 ⇒ 确认即建新歌）
      3. 最长公共子串模糊匹配    → 老歌，自动入库（口径沿用历史：l>=2 且占比 >=0.6）
      4. 都认不出                → None（进待定清单）
    """
    k = norm(song)
    if k in idx:
        return idx[k]
    if aliases:
        a = aliases.get(k)
        if a:
            idx.setdefault(norm(a), a)
            return a
    best, bl = None, 0
    for kk, nn in idx.items():
        l = lcs_len(k, kk)
        if l >= 2 and l / max(len(k), len(kk)) >= 0.6 and l > bl:
            best, bl = nn, l
    return best


def save_pending(rows):
    """待定清单累加（按 曲名+来源 去重），不动已有条目。"""
    old = []
    if os.path.exists(PENDING):
        try:
            old = json.load(open(PENDING, encoding='utf-8'))
        except Exception:
            old = []
    seen = {(x.get('song'), x.get('src'), x.get('d')) for x in old}
    n = 0
    for r in rows:
        key = (r.get('song'), r.get('src'), r.get('d'))
        if key in seen:
            continue
        seen.add(key)
        old.append(r)
        n += 1
    old.sort(key=lambda x: (str(x.get('d') or ''), str(x.get('song') or '')), reverse=True)
    json.dump(old, open(PENDING, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return n, len(old)


def py_of(name):
    from pypinyin import lazy_pinyin, Style
    s = str(name).strip()
    if not s:
        return ['', '', '#']
    extra = ''.join(re.findall(r'[（(]([^）)]*)[）)]', s))
    extra = re.sub(r'[^a-z0-9]', '', extra.lower())
    base = re.sub(r'[（(][^）)]*[）)]', '', s).strip() or s
    letter, full, abbr = '#', '', ''
    if re.match(r'[A-Za-z]', base[0]):
        low = re.sub(r'[^a-z0-9]', '', base.lower())
        full, abbr, letter = low, low, base[0].upper()
    elif re.findall(r'[\u4e00-\u9fff]', base):
        full = re.sub(r'[^a-z0-9]', '', ''.join(lazy_pinyin(base)).lower())
        abbr = re.sub(r'[^a-z0-9]', '', ''.join(lazy_pinyin(base, style=Style.FIRST_LETTER)).lower())
        letter = (abbr[0].upper() if abbr else '#')
    if not full:
        full = base.lower()
    return [full + extra, abbr + extra, letter]


def load_songs(path):
    s = open(path, encoding='utf-8').read()
    head = 'window.__SONGS__ = '
    body = s[s.index(head) + len(head):s.rindex(';')]
    return json.loads(body), head


# 🔴 线上最新场次 ＞ 本地快照（详见 load_archive 注释）
PERF_API = 'https://idol.wyc0518.cc/api/performances'


def load_archive():
    """「日期 → liveId」的场次清单：**线上 API 优先 + 本地 archive.js 兜底**，两者取并集。

    🔴 只信本地快照 ⇒ 所有新公演的 unit 都会被静默跳过：
    scrape.yml 改成「只写 KV、不写仓库」之后，site/data/archive.js 就停在最后一次手工提交那天
    （2026-09-27 实况：线上 279 场，本地只有 277 场、最晚 9/13；9/26《拾忆·TEAM NIII·第二十八场》
    只在线上有）⇒ pick_live('2026-09-26') 返 None ⇒ 那场的 cut unit 永远进不了曲目库。
    线上 KV 由 CF Cron 每 15 分钟刷新，是新场次唯一的第一手来源（公开读，但**必须带浏览器 UA，否则 403**）。
    """
    by_id = {}
    local, online = [], []
    try:
        s = open(ARCHIVE, encoding='utf-8').read()
        local = json.loads(s[s.index('{'):s.rindex('}') + 1])['performances']
    except Exception as e:
        print('  ! 本地 %s 读失败：%s' % (os.path.basename(ARCHIVE), e))
    for p in local:
        by_id.setdefault(str(p.get('liveId')), p)

    try:
        req = urllib.request.Request(PERF_API, headers={'User-Agent': UA, 'Accept': 'application/json'})
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 绕开本机/沙箱代理
        online = json.loads(op.open(req, timeout=25).read().decode('utf-8'))
    except Exception as e:
        print('  ! 拉不到线上场次（%s），本次只用本地快照：%s' % (PERF_API, e))
    for p in online:
        by_id.setdefault(str(p.get('liveId')), p)          # 本地已有的不动（保原有字段口径）

    print('  场次源：本地 %d 场 + 线上 %d 场 → 去重 %d 场'
          % (len(local), len(online), len(by_id)))
    return list(by_id.values())


def _hint_score(hint, p):
    """cut 标题里的剧目提示与某场公演的匹配分（0 = 不沾边）。只用于同日多场时二选一。

    🔴 UP 标题常打错字（`《Boxing dạy》黄绿大对决` vs 场次名 `《Boxing Day》黄绿大对决`），
       《》里整段精确包含会失配 ⇒ 再按「长英文词命中 / 连续中文片段命中」给次优分。
    """
    hay = ((p.get('subTitle') or '') + ' ' + (p.get('title') or '')).lower()
    hay_n = norm(hay)
    if not hay_n:
        return 0
    best = 0
    for m in re.finditer(r'《([^》]+)》', hint or ''):
        c = m.group(1).lower()
        cn = norm(c)
        if cn and cn in hay_n:
            return 10
        for w in re.findall(r'[a-z]{4,}', c):
            if w in hay:
                best = max(best, 6)
        for seg in re.findall(r'[\u4e00-\u9fff]{2,}', c):
            if seg in hay:
                best = max(best, 5)
    return best


def pick_live(day, perfs, title_hint=''):
    """某天的公演场次 → liveId。同日多场用剧目名二次匹配；匹配不了返回 None（不乱挂）"""
    same = [p for p in perfs if p.get('stime') and bj(p['stime']).startswith(day)]
    if len(same) == 1:
        return same[0]
    if len(same) > 1 and title_hint:
        scored = sorted(((_hint_score(title_hint, p), i, p) for i, p in enumerate(same)),
                        key=lambda x: (-x[0], x[1]))
        if scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return scored[0][2]
        return None
    return None


def cut_title_map():
    """bvid → 视频标题（从 bili-videos / 甜橙小铺两个源建索引）。老 cut-units 记录没存标题时用它兜底。"""
    out = {}
    try:
        for v in json.load(open(VIDEOS, encoding='utf-8'))['videos']:
            if v.get('bvid'):
                out.setdefault(v['bvid'], v.get('title') or '')
    except Exception:
        pass
    try:
        for v in json.load(open(ORANGE, encoding='utf-8')):
            if v.get('bvid'):
                out.setdefault(v['bvid'], v.get('title') or '')
    except Exception:
        pass
    return out


def merge(args):
    if not os.path.exists(UNITS):
        print('没有 %s，先跑 --fetch 或手工建' % UNITS); return 1
    units = json.load(open(UNITS, encoding='utf-8'))
    d, head = load_songs(SONGS_SITE)
    perfs = load_archive()
    titles = cut_title_map()

    idx = {norm(k): k for k in d['bySong']}
    aliases = load_aliases()
    added, nomatch, unknown = [], [], []
    new_lids = set()
    for u in units:
        raw_song = u.get('song')
        if not raw_song:
            continue
        # 🔴 认不出的曲名**不建新歌**：进待定清单等站长确认（2026-09-27 定）
        song = canon(raw_song, idx, aliases)
        if song is None:
            unknown.append({'song': raw_song, 'd': u.get('d') or '', 'src': u.get('src') or '',
                            'bvid': u.get('bvid') or '', 'p': u.get('p') or '',
                            'lid': str(u.get('lid') or ''),
                            'occ': (u.get('occ') or ''),
                            'note': '曲库里没有这个曲名，也没能模糊匹配上（待确认）'})
            continue
        # 🔴 人工指定的场次优先：同一天有多场公演时脚本不敢猜，站长说挂哪场就挂哪场
        #    （在 cut-units.json 里给该条写 `"lid": "<liveId>"` 即可）
        forced = str(u.get('lid') or '')
        p = None
        if forced:
            p = next((x for x in perfs if str(x.get('liveId')) == forced), None)
        if p is not None:
            day = u.get('d') or bj(p['stime'], '%Y-%m-%d')
        else:
            day = u.get('d') or ''
            if not day:
                continue
            # 同日多场（如 2026-12-26 有 TEAM Z 午场 + Boxing Day 晚场）：用 cut 标题的剧目名二选一
            hint = u.get('t') or titles.get(str(u.get('bvid') or ''), '')
            p = pick_live(day, perfs, hint)
        if not p:
            nomatch.append([day, song, '当天没有唯一对应的公演场次'])
            continue
        lid = str(p['liveId'])
        if lid not in d['info']:
            d['info'][lid] = {'d': day, 't': bj(p['stime'], '%H:%M'),
                              'n': (p.get('subTitle') or p.get('title') or '公演').strip()}
            new_lids.add(lid)
        if song in (d['byLive'].get(lid) or []):
            continue                                  # 已有，跳过（幂等）
        d['byLive'].setdefault(lid, []).append(song)
        d['bySong'].setdefault(song, []).append(lid)
        if song not in d['py']:
            d['py'][song] = py_of(song)
        added.append([day, (p.get('subTitle') or p.get('title') or '')[:26], song])

    # 待定清单（无论本次有没有新增都要落盘，别让「没新增」把待确认的曲名吞掉）
    if unknown:
        n_new, n_all = save_pending(unknown)
        print('⚠️ 认不出的曲名 %d 条（本次新增 %d）→ 待定清单 %s（共 %d 条，等站长确认后才会进曲目库）'
              % (len(unknown), n_new, os.path.basename(PENDING), n_all))
        for x in unknown[:20]:
            print('   《%s》  %s  来源=%s  %s' % (x['song'], x['d'], x['src'], x['bvid'] or x['lid'] or ''))

    if not added:
        print('没有需要新增的曲目（已全部收录）')
        for n in nomatch[:20]:
            print('   跳过:', n)
        return 0

    # order 重算（= [曲名, 场次数] 降序）
    d['order'] = sorted([[k, len(v)] for k, v in d['bySong'].items()], key=lambda x: (-x[1], x[0]))
    # 🔴 stat 不能按现有数据重算：它的 rows 是「源表行数」（去重前），perfs 与 len(info) 口径也不一致，
    #    各自保持原口径 + 本次增量即可，否则历史数字会整体漂移。
    st = dict(d.get('stat') or {})
    st['rows'] = int(st.get('rows') or 0) + len(added)
    st['perfs'] = int(st.get('perfs') or 0) + len(new_lids)
    st['songs'] = len(d['bySong'])
    d['stat'] = st

    print('将新增 %d 条：' % len(added))
    for a in added:
        print('   %s  %s  →  %s' % (a[0], a[1], a[2]))
    print('曲目库：%d 场 / %d 条 / %d 首' % (st['perfs'], st['rows'], st['songs']))
    if nomatch:
        print('没对上场次的 %d 条：' % len(nomatch))
        for n in nomatch[:20]:
            print('   ', n)
    if args.dry:
        print('\n[dry] 未写文件')
        return 0

    out = head + json.dumps(d, ensure_ascii=False, separators=(',', ':')) + ';\n'
    open(SONGS_SITE, 'w', encoding='utf-8').write(out)
    shutil.copyfile(SONGS_SITE, SONGS_DIST)
    print('已写 %s → %s' % (SONGS_SITE, SONGS_DIST))

    stamp = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=8)
    newver = args.ver or ('%04d%02d%02da%d' % (stamp.year, stamp.month, stamp.day, args.bump))
    bump_index(newver)
    print('版本号已升到 %s' % newver)
    return 0


def bump_index(newver):
    n = 0
    for f in (INDEX_SITE, INDEX_DIST):
        if not os.path.exists(f):
            continue
        s = open(f, encoding='utf-8').read()
        ns = re.sub(r'(songs\.js\?v=)[0-9a-zA-Z]+', r'\g<1>' + newver, s)
        if ns != s:
            open(f, 'w', encoding='utf-8').write(ns)
            n += 1
    print('index.html 版本号更新 %d 处 → %s' % (n, newver))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--fetch', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--only')
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--bump', type=int, default=29)
    ap.add_argument('--ver')
    a = ap.parse_args()
    sys.exit(fetch(a) if a.fetch else merge(a))
