#!/usr/bin/env python3
"""
把一场公演的全部「全景 fo」转成 1080p（2026-12-16 起取微博 mp4_1080p 原片，-c copy 重封装）上传 R2，并生成 site/data/stage-focus.js。

为什么视频不进仓库：11.28 一场就 87 分钟、20 条、约 560MB，进 git 会让 clone 和每次
Cloudflare 构建都变慢一大截。视频放 R2 的 stage-fo/ 前缀，前端通过 worker 的
/api/fo/stage-fo/xxx.mp4 读（worker 支持 Range，拖进度条才能用）。

歌单顺序在 scripts/stage-fo-order.json（站长校对过的现场顺序，不是发博顺序）。

用法（CI 里由 .github/workflows/fo-upload.yml 调用）：
  WEIBO_COOKIE=... R2_BUCKET=... AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
  R2_ENDPOINT=https://<account>.r2.cloudflarestorage.com \
  python3 scripts/build-stage-fo.py

本机没有 R2 凭证时：加 --no-upload 只转码 + 写数据文件（视频留 /tmp）。
"""
import json, os, re, subprocess, sys, shutil, urllib.request, urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORDER_FILE = os.path.join(ROOT, "scripts", "stage-fo-order.json")
OUT_FILE = os.path.join(ROOT, "site", "data", "stage-focus.js")
TMP = os.environ.get("FO_TMP", "/tmp/stage-fo")
UID = os.environ.get("UID_WB", "7730075207")
NO_UPLOAD = "--no-upload" in sys.argv or not os.environ.get("R2_BUCKET")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

FF = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
if not FF:
    try:
        import imageio_ffmpeg
        FF = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        FF = None


def log(*a):
    print("[stage-fo]", *a, flush=True)


def fetch_list(cookie, pages=2):
    items = []
    for p in range(1, pages + 1):
        url = f"https://weibo.com/ajax/statuses/mymblog?uid={UID}&page={p}&feature=0"
        req = urllib.request.Request(url, headers={
            "user-agent": UA, "cookie": cookie, "referer": f"https://weibo.com/u/{UID}",
            "x-requested-with": "XMLHttpRequest", "accept": "application/json, text/plain, */*",
        })
        with urllib.request.urlopen(req, timeout=40) as r:
            j = json.loads(r.read().decode("utf-8"))
        for mb in j.get("data", {}).get("list", []):
            items.append(mb)
    return items


def best_url(mi):
    """2026-12-16 站长：全景 FO 应该是 1080p。微博 media_info.playback_list 里同一条视频有
    mp4_2160p60 / mp4_1440p60 / mp4_1080p / mp4_720p 多档（mp4_720p_mp4 只是最老那档），
    优先取 mp4_1080p（1920×1080 H.264），没有才回退 720p 老字段。"""
    pl = mi.get("playback_list") or []
    def defof(x):
        return x.get("definition") or (x.get("play_info") or {}).get("definition") or (x.get("play_info") or {}).get("label") or x.get("label") or ""
    for want in ("mp4_1080p",):
        for x in pl:
            if defof(x) == want:
                u = (x.get("play_info") or {}).get("url") or x.get("url") or ""
                if u:
                    return u
    return mi.get("mp4_1080p") or mi.get("mp4_720p_mp4") or mi.get("stream_url_hd") or ""


def pick(mb):
    pi = mb.get("page_info") or {}
    mi = pi.get("media_info") or {}
    return {
        "id": mb.get("mblogid"),
        "at": mb.get("created_at", ""),
        "dur": int(mi.get("duration") or 0),
        "url": best_url(mi),
        "is_video": pi.get("object_type") == "video" or pi.get("type") == "11",
    }


def download(url, dest):
    req = urllib.request.Request(url, headers={"user-agent": UA, "referer": "https://weibo.com/"})
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    return os.path.getsize(dest)


def transcode(src, out):
    # 2026-12-16：1080p 源本身就是 H.264 1920×1080 30fps（~3.3Mbps）+ AAC 立体声，
    # 不再二次压缩（旧做法 scale=-2:720 + crf27 + 1100k 把 1080p 砍成 720p 还压糊了）。
    # 直接 -c copy + faststart 重封装做流式播放（几秒完成，零画质损失）。
    cmd = [FF, "-y", "-i", src, "-c", "copy", "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def poster(src, out, dur):
    ts = min(6, max(1, dur * 0.12))
    subprocess.run([FF, "-y", "-ss", str(ts), "-i", src, "-frames:v", "1",
                    "-vf", "scale=1920:1080", "-q:v", "3", out],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    order = json.load(open(ORDER_FILE, encoding="utf-8"))
    cookie = os.environ.get("WEIBO_COOKIE", "").strip()
    if not cookie:
        p = os.path.join(ROOT, "private-data", "weibo-cookie.txt")
        if os.path.exists(p):
            cookie = open(p, encoding="utf-8").read().strip()
    if not cookie:
        sys.exit("没有 WEIBO_COOKIE")
    if not FF:
        sys.exit("没有 ffmpeg")

    log("抓微博列表…")
    lst = fetch_list(cookie)
    byid = {}
    for mb in lst:
        m = pick(mb)
        if m["is_video"] and m["url"]:
            byid[m["id"]] = m
    log(f"拿到视频 {len(byid)} 条")

    os.makedirs(TMP, exist_ok=True)
    rows = []
    for i, (song, mid) in enumerate(order["songs"], 1):
        m = byid.get(mid)
        if not m:
            log(f"⚠️ 第 {i} 首《{song}》没对上 {mid}（可能被删/改可见性），跳过")
            continue
        src = os.path.join(TMP, f"src-{i}.mp4")
        out = os.path.join(TMP, f"fo-{i}-1080.mp4")
        jpg = os.path.join(TMP, f"fo-{i}-1080.jpg")
        if not (os.path.exists(out) and os.path.getsize(out) > 100000):
            log(f"{i:2d}. 下载 {song} …")
            download(m["url"], src)
            log(f"{i:2d}. 转码 {song} …")
            transcode(src, out)
            try:
                os.remove(src)
            except OSError:
                pass
        poster(out, jpg, m["dur"])
        mb_size = round(os.path.getsize(out) / 1048576, 1)
        key = f"stage-fo/fo-{i}-1080.mp4"
        if not NO_UPLOAD:
            subprocess.run(["aws", "s3", "cp", out, f"s3://{os.environ['R2_BUCKET']}/{key}",
                            "--endpoint-url", os.environ["R2_ENDPOINT"],
                            "--content-type", "video/mp4", "--only-show-errors"], check=True)
            subprocess.run(["aws", "s3", "cp", jpg, f"s3://{os.environ['R2_BUCKET']}/stage-fo/fo-{i}-1080.jpg",
                            "--endpoint-url", os.environ["R2_ENDPOINT"],
                            "--content-type", "image/jpeg", "--only-show-errors"], check=True)
        rows.append({
            "n": i, "id": mid, "song": song, "dur": m["dur"],
            "date": "", "time": (m["at"][11:16] if len(m["at"]) > 16 else ""),
            "src": "/api/fo/" + key,
            "poster": "/api/fo/stage-fo/fo-%d-1080.jpg" % i,
            "link": f"https://weibo.com/{UID}/{mid}",
            "size": mb_size,
        })
        # "Sat Nov 28 20:12:04 +0800 2026" → date=11-28
        try:
            mon = {"Jan": "01", "Feb": "02", "Mar": "03", "Apr": "04", "May": "05", "Jun": "06",
                   "Jul": "07", "Aug": "08", "Sep": "09", "Oct": "10", "Nov": "11", "Dec": "12"}[m["at"][4:7]]
            rows[-1]["date"] = f"{mon}-{m['at'][8:10]}"
        except Exception:
            rows[-1]["date"] = ""
        log(f"{i:2d}. {song} {m['dur']}s {mb_size}MB ✓")

    data = {
        "title": order.get("title"), "account": order.get("account"),
        "days": order.get("wdays"), "count": len(rows),
        "minutes": round(sum(r["dur"] for r in rows) / 60),
        "items": rows,
    }
    js = ("/* 全景 FO —— 视频在 R2（stage-fo/），由 worker /api/fo 直出；\n"
          " * 歌单顺序来自 scripts/stage-fo-order.json（站长校对的现场顺序）。\n"
          " * 自动生成：scripts/build-stage-fo.py，别手改。 */\n"
          "window.__STAGE_FOCUS__ = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n")
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    open(OUT_FILE, "w", encoding="utf-8").write(js)
    log(f"写好 {OUT_FILE}（{len(rows)} 首 / {data['minutes']} 分钟）")


if __name__ == "__main__":
    main()
