# -*- coding: utf-8 -*-
"""
Audius 免费正版音乐 API 客户端。

Audius 是面向创作者的开放音乐平台，官方公开 API、无需注册密钥，
所有歌曲均可合法在线播放（艺人自愿上传）。

文档: https://docs.audius.org/api
"""

import hashlib
import os
import random
import re
import threading
from datetime import date

import requests
from kivy.clock import Clock

HOST = "https://api.audius.co"

# 每日推荐用的曲风轮换
DAILY_GENRES = ["Electronic", "Hip-Hop/Rap", "Pop", "Rock", "Ambient",
                "House", "Techno", "Jazz", "Dubstep", "Lo-Fi"]

_session = requests.Session()
_session.headers["User-Agent"] = "suitingsong/0.2"

# 调试用：设为 callable(msg) 可在线程关键点输出追踪
debug_trace = None


def _trace(msg):
    if debug_trace:
        try:
            debug_trace(msg)
        except Exception:
            pass


def _thread(fn, on_done, on_error):
    """在后台线程执行网络请求，结果通过 Clock 回到 UI 线程。"""

    def run():
        _trace("thread:start")
        try:
            result = fn()
        except Exception as exc:
            msg = str(exc)
            _trace("thread:error " + msg[:80])
            if on_error:
                Clock.schedule_once(lambda dt: on_error(msg), 0)
            return
        _trace("thread:done")
        Clock.schedule_once(lambda dt: on_done(result), 0)

    threading.Thread(target=run, daemon=True).start()


def normalize(track):
    """把 API 返回的曲目整理成 App 内部格式。"""
    user = track.get("user") or {}
    art = (track.get("artwork") or {}).get("480x480") or \
          (track.get("artwork") or {}).get("150x150") or ""
    return {
        "id": "audius:" + track["id"],
        "key": "audius:" + track["id"],
        "title": track.get("title") or "未知标题",
        "artist": user.get("name") or "未知艺人",
        "duration": int(track.get("duration") or 0),
        "artwork": art,
        "url": "%s/v1/tracks/%s/stream?app_name=suitingsong" % (HOST, track["id"]),
        "genre": track.get("genre") or "",
        "play_count": int(track.get("play_count") or 0),
    }


def _get(path, **params):
    r = _session.get(HOST + path, params=params, timeout=25)
    r.raise_for_status()
    return r.json()["data"]


def fetch_trending(on_done, on_error, genre=None, limit=60):
    def job():
        data = _get("/v1/tracks/trending", genre=genre or "", limit=limit)
        return [normalize(t) for t in data if t.get("id")]

    _thread(job, on_done, on_error)


def fetch_underground(on_done, on_error, limit=40):
    def job():
        data = _get("/v1/tracks/trending-underground", limit=limit)
        return [normalize(t) for t in data if t.get("id")]

    _thread(job, on_done, on_error)


def search(query, on_done, on_error, limit=30):
    def job():
        data = _get("/v1/tracks/search", query=query, limit=limit)
        # 过滤掉非音频条目（如长播客）
        return [normalize(t) for t in data
                if t.get("id") and t.get("is_streamable", True)
                and int(t.get("duration") or 0) < 1800]

    _thread(job, on_done, on_error)


def fetch_daily(on_done, on_error, limit=12):
    """每日推荐：按日期做确定性抽样，同一天刷新结果一致。"""
    def job():
        pools = []
        try:
            pools.append(_get("/v1/tracks/trending", limit=100))
        except Exception:
            pass
        try:
            pools.append(_get("/v1/tracks/trending-underground", limit=60))
        except Exception:
            pass
        genre = DAILY_GENRES[date.today().timetuple().tm_yday % len(DAILY_GENRES)]
        try:
            pools.append(_get("/v1/tracks/trending", genre=genre, limit=40))
        except Exception:
            pass

        seen, flat = set(), []
        for pool in pools:
            for t in pool:
                if t.get("id") and t["id"] not in seen:
                    seen.add(t["id"])
                    flat.append(t)

        rng = random.Random(date.today().isoformat())
        # 热门优先 + 随机探索
        flat.sort(key=lambda t: int(t.get("play_count") or 0), reverse=True)
        head = flat[:30]
        tail = flat[30:]
        rng.shuffle(tail)
        picked = head[: max(limit - 4, 0)] + tail[:4] + flat[-2:]
        # 去重并截断
        out, ids = [], set()
        for t in picked:
            if t.get("id") and t["id"] not in ids:
                ids.add(t["id"])
                out.append(normalize(t))
        return out[:limit], genre

    _thread(job, on_done, on_error)


def cache_file_name(meta):
    """把在线曲目映射成安全的本地文件名（artist - title.mp3）。"""
    raw = "%s - %s" % (meta.get("artist", ""), meta.get("title", ""))
    raw = raw.replace("audius:", "").strip() or "track"
    safe = re.sub(r'[\\/:*?"<>|\r\n]+', "_", raw).strip(" ._")[:80]
    return safe + ".mp3"


def cache_track(meta, dest_dir, on_done, on_error, on_progress=None):
    """把在线歌曲下载到本地缓存目录（边下边回调进度 0-100）。"""
    def job():
        _trace("cache:begin " + meta["title"][:24])
        os.makedirs(dest_dir, exist_ok=True)
        path = os.path.join(dest_dir, cache_file_name(meta))
        tmp = path + ".part"
        last = [-1]

        with _session.get(meta["url"], stream=True, timeout=60) as r:
            _trace("cache:connected %s %s" % (r.status_code,
                                              r.headers.get("content-length")))
            r.raise_for_status()
            total = int(r.headers.get("content-length") or 0)
            done = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
                        done += len(chunk)
                        if on_progress and total:
                            pct = int(done * 100 / total)
                            if pct != last[0] and pct % 5 == 0:
                                last[0] = pct
                                Clock.schedule_once(
                                    lambda dt, p=pct: on_progress(p), 0)
        _trace("cache:replace")
        os.replace(tmp, path)
        _trace("cache:ok")
        return path

    _thread(job, on_done, on_error)


def path_hash(path):
    return hashlib.md5(path.encode("utf-8")).hexdigest()[:12]


def fetch_file(url, path, on_done, on_error):
    """下载任意 URL 到指定文件（封面图等小文件用）。"""
    def job():
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if os.path.exists(path):
            return path
        r = _session.get(url, timeout=20)
        r.raise_for_status()
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, path)
        return path

    _thread(job, on_done, on_error)


def art_cache_path(url):
    return "art_" + hashlib.md5(url.encode("utf-8")).hexdigest()[:16] + ".jpg"
