# -*- coding: utf-8 -*-
"""
随身听 —— 本地 + 在线音乐播放器

- 本地：启动自动扫描手机 Music 文件夹，点开即播
- 在线：接入 Audius 开放 API（免费、无需密钥的正版曲库），
        提供每日推荐、关键词搜索、喜欢收藏、一键缓存到本地
- 收藏：所有标过 ♥ 的歌，在线/本地都在这里

电脑上预览：  python main.py
打包手机 APK：buildozer android debug（或仓库里的 GitHub Actions）
"""

import os
import sys
import time
from pathlib import Path

# 电脑上预览时用 sdl2 音频后端（在线播放走先缓存再播放，不依赖流媒体）
if sys.platform not in ("android", "ios"):
    os.environ.setdefault("KIVY_AUDIO", "sdl2")

# 图像解码统一用 sdl2/pil，避开 ffpyplayer 原生崩溃
os.environ.setdefault("KIVY_IMAGE", "img_sdl2,img_dds,img_tex,img_pil")

# 电脑上预览时用手机竖屏尺寸
from kivy.config import Config

if sys.platform not in ("android", "ios"):
    Config.set("graphics", "width", "390")
    Config.set("graphics", "height", "780")

import online
from kivy.app import App
from kivy.clock import Clock
from kivy.core.audio import SoundLoader
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty
from kivy.storage.jsonstore import JsonStore
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.slider import Slider
from kivy.uix.textinput import TextInput
from kivy.utils import platform

APP_NAME = "随身听"
ASSETS = Path(__file__).resolve().parent / "assets"

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".ogg", ".oga", ".wav", ".flac",
              ".opus", ".wma", ".m4b"}
MAX_TRACKS = 500

# ----------------------------- 配色 -----------------------------
BG = (0.055, 0.062, 0.086, 1)
CARD = (0.098, 0.106, 0.141, 1)
BTN = (0.145, 0.160, 0.204, 1)
ACCENT = (0.290, 0.550, 0.980, 1)
LIKE = (0.930, 0.270, 0.430, 1)
TEXT = (0.930, 0.940, 0.970, 1)
SUBTEXT = (0.580, 0.620, 0.720, 1)

FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansCJKsc-Regular.otf",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/DroidSansFallback.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyh.ttf",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def install_cjk_font():
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                LabelBase.register(name="Roboto", fn_regular=path)
                return path
            except Exception:
                continue
    return None


install_cjk_font()


def fmt_time(seconds):
    seconds = int(max(0, seconds or 0))
    return "%d:%02d" % (seconds // 60, seconds % 60)


# 桌面端 ffpyplayer 播放中的对象不能销毁（会原生崩溃），只暂停并保活
_RETIRED_FFPY = []


def make_label(text="", color=TEXT, size=sp(15), bold=False, halign="left"):
    label = Label(text=text, color=color, font_size=size, bold=bold,
                  halign=halign, valign="middle")
    label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
    return label


class RoundedButton(Button):
    def __init__(self, bg=BTN, radius=14, **kwargs):
        super().__init__(**kwargs)
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self._bg = bg
        with self.canvas.before:
            self._color = Color(*bg)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size,
                                          radius=[dp(radius)])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size

    def on_state(self, instance, value):
        if value == "down":
            self._color.rgba = tuple(min(1.0, c * 1.35) for c in self._bg[:3]) + (self._bg[3],)
        else:
            self._color.rgba = self._bg


class TabButton(RoundedButton):
    active = BooleanProperty(False)

    def __init__(self, text, **kwargs):
        super().__init__(text=text, font_size=sp(14), bold=True,
                         radius=12, **kwargs)
        self.bind(active=self._paint)
        self._paint()

    def _paint(self, *_):
        self._bg = ACCENT if self.active else BTN
        self._color.rgba = self._bg
        self.color = (1, 1, 1, 1) if self.active else SUBTEXT


class HeartButton(RoundedButton):
    liked = BooleanProperty(False)

    def __init__(self, **kwargs):
        super().__init__(text="♡", font_size=sp(18), radius=10,
                         size_hint_x=None, width=dp(44), **kwargs)
        self.bind(liked=self._paint)
        self._paint()

    def _paint(self, *_):
        self._bg = LIKE if self.liked else BTN
        self._color.rgba = self._bg
        self.color = (1, 1, 1, 1)


class SongRow(BoxLayout):
    """列表行：主按钮（点击播放）+ 喜欢 + 可选缓存按钮。"""

    def __init__(self, app, key, title, subtitle, liked=False,
                 cacheable=False, cached=False, **kwargs):
        super().__init__(orientation="horizontal", spacing=dp(6),
                         size_hint_y=None, height=dp(56), **kwargs)
        self.app = app
        self.key = key

        main = RoundedButton(
            text=title if not subtitle else "%s  ·  %s" % (title, subtitle),
            font_size=sp(13.5), halign="left", valign="middle",
            radius=12)
        main.text_size = (None, None)
        main.bind(width=lambda inst, w: setattr(inst, "text_size", (max(w - dp(20), dp(60)), None)),
                  on_release=lambda *_: app.play_by_key(key))
        self.add_widget(main)

        heart = HeartButton(liked=liked)
        heart.bind(on_release=lambda *_: app.toggle_like(key))
        self.add_widget(heart)

        if cacheable:
            cache = RoundedButton(text="已缓存" if cached else "缓存",
                                  font_size=sp(12), radius=10,
                                  size_hint_x=None, width=dp(66))
            if cached:
                cache.disabled = True
            else:
                cache.bind(on_release=lambda *_: app.cache_online(key))
            self.add_widget(cache)

    def sync_heart(self, liked):
        for child in self.children:
            if isinstance(child, HeartButton):
                child.liked = liked


class SeekSlider(Slider):
    def __init__(self, **kwargs):
        super().__init__(min=0, max=1, value=0, **kwargs)
        self.dragging = False

    def on_touch_down(self, touch):
        if self.collide_point(*touch.pos):
            self.dragging = True
        return super().on_touch_down(touch)

    def on_touch_up(self, touch):
        result = super().on_touch_up(touch)
        if self.dragging:
            self.dragging = False
            app = App.get_running_app()
            if app:
                app.seek_to(self.value)
        return result


class MusicApp(App):

    # ----------------------------- 初始化 -----------------------------
    def build(self):
        self.title = APP_NAME
        Window.clearcolor = BG
        if platform not in ("android", "ios"):
            Window.size = (390, 780)

        self.store = JsonStore(os.path.join(self.user_data_dir, "data.json"))
        self.cache_dir = os.path.join(self.user_data_dir, "music")
        os.makedirs(self.cache_dir, exist_ok=True)

        self.likes = {}          # key -> meta
        self.online_results = [] # 当前在线列表
        self.daily_genre = ""
        self.local_keys = {}     # path -> key
        self.current_meta = None
        self.sound = None
        self.playing = False
        self.duration = 0.0
        self._pos_base = 0.0
        self._pos_t0 = 0.0
        self._ending = False

        try:
            if self.store.exists("likes"):
                self.likes = dict(self.store.get("likes")["data"])
        except Exception:
            self.likes = {}

        self.root_box = self._build_ui()
        Clock.schedule_interval(self._tick, 0.25)

        if platform == "android":
            self._request_permissions()

        Clock.schedule_once(lambda dt: self.refresh_local(autoplay=True), 0.4)
        Clock.schedule_once(lambda dt: self.refresh_daily(), 0.8)
        return self.root_box

    # ----------------------------- 界面 -----------------------------
    def _build_ui(self):
        root = BoxLayout(orientation="vertical",
                         padding=[dp(16), dp(10), dp(16), dp(10)],
                         spacing=dp(10))

        head = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
        head.add_widget(make_label(APP_NAME, size=sp(24), bold=True))
        self.count_label = make_label("", color=SUBTEXT, size=sp(12), halign="right")
        self.count_label.size_hint_x = None
        self.count_label.width = dp(80)
        head.add_widget(self.count_label)
        root.add_widget(head)

        # 标签栏
        tabs = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
        self.tab_local = TabButton("本地", active=True)
        self.tab_online = TabButton("在线")
        self.tab_likes = TabButton("收藏")
        for tab in (self.tab_local, self.tab_online, self.tab_likes):
            tab.size_hint_x = 1
        self.tab_local.bind(on_release=lambda *_: self.switch_tab("local"))
        self.tab_online.bind(on_release=lambda *_: self.switch_tab("online"))
        self.tab_likes.bind(on_release=lambda *_: self.switch_tab("likes"))
        tabs.add_widget(self.tab_local)
        tabs.add_widget(self.tab_online)
        tabs.add_widget(self.tab_likes)
        root.add_widget(tabs)

        # 正在播放卡片（三个标签共用）
        card = BoxLayout(orientation="vertical", size_hint_y=None,
                         height=dp(224), padding=dp(12), spacing=dp(6))
        with card.canvas.before:
            Color(*CARD)
            card._rect = RoundedRectangle(pos=card.pos, size=card.size,
                                          radius=[dp(20)])
        card.bind(pos=lambda inst, val: setattr(inst._rect, "pos", val),
                  size=lambda inst, val: setattr(inst._rect, "size", val))

        top_row = BoxLayout(spacing=dp(10), size_hint_y=None, height=dp(64))
        self.cover = Image(source=str(ASSETS / "icon.png"),
                           size_hint=(None, None), size=(dp(64), dp(64)),
                           fit_mode="contain")
        top_row.add_widget(self.cover)
        info = BoxLayout(orientation="vertical", spacing=dp(2))
        self.now_title = make_label("等待播放", size=sp(17), bold=True)
        self.now_artist = make_label("点一首歌开始听", color=SUBTEXT, size=sp(12))
        info.add_widget(self.now_title)
        info.add_widget(self.now_artist)
        top_row.add_widget(info)
        card.add_widget(top_row)

        self.seek_slider = SeekSlider(size_hint_y=None, height=dp(30))
        card.add_widget(self.seek_slider)

        times = BoxLayout(size_hint_y=None, height=dp(18))
        self.pos_label = make_label("0:00", color=SUBTEXT, size=sp(12))
        self.dur_label = make_label("0:00", color=SUBTEXT, size=sp(12), halign="right")
        times.add_widget(self.pos_label)
        times.add_widget(self.dur_label)
        card.add_widget(times)
        root.add_widget(card)

        # 播放控制
        controls = BoxLayout(size_hint_y=None, height=dp(54), spacing=dp(10))
        prev_btn = RoundedButton(text="上一首", font_size=sp(14), radius=14)
        prev_btn.bind(on_release=lambda *_: self.prev_track())
        self.play_btn = RoundedButton(text="播放", bg=ACCENT, font_size=sp(16),
                                      bold=True, radius=14)
        self.play_btn.bind(on_release=lambda *_: self.toggle_play())
        next_btn = RoundedButton(text="下一首", font_size=sp(14), radius=14)
        next_btn.bind(on_release=lambda *_: self.next_track())
        controls.add_widget(prev_btn)
        self.play_btn.size_hint_x = 1.4
        controls.add_widget(self.play_btn)
        controls.add_widget(next_btn)
        root.add_widget(controls)

        # 标签内容区
        self.content = BoxLayout()
        root.add_widget(self.content)

        self.local_view = self._build_local_view()
        self.online_view = self._build_online_view()
        self.likes_view = self._build_likes_view()
        self.switch_tab("local")

        self.status_label = make_label("", color=SUBTEXT, size=sp(11))
        self.status_label.size_hint_y = None
        self.status_label.height = dp(18)
        root.add_widget(self.status_label)

        self.refresh_local()
        return root

    def _make_scroll(self):
        scroll = ScrollView(bar_width=dp(3))
        box = GridLayout(cols=1, spacing=dp(8), size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        scroll.add_widget(box)
        return scroll, box

    def _build_local_view(self):
        box = BoxLayout(orientation="vertical", spacing=dp(8))
        bar = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        bar.add_widget(make_label("播放列表", size=sp(15), bold=True))
        add_btn = RoundedButton(text="添加音乐", font_size=sp(12), radius=10,
                                size_hint_x=None, width=dp(86))
        add_btn.bind(on_release=lambda *_: self.open_folder_picker())
        refresh_btn = RoundedButton(text="刷新", font_size=sp(12), radius=10,
                                    size_hint_x=None, width=dp(56))
        refresh_btn.bind(on_release=lambda *_: self.refresh_local())
        bar.add_widget(add_btn)
        bar.add_widget(refresh_btn)
        box.add_widget(bar)
        self.local_scroll, self.local_box = self._make_scroll()
        box.add_widget(self.local_scroll)
        return box

    def _build_online_view(self):
        box = BoxLayout(orientation="vertical", spacing=dp(8))
        search_row = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(8))
        self.search_input = TextInput(hint_text="搜索歌曲 / 艺人",
                                      multiline=False, font_size=sp(13),
                                      background_color=CARD,
                                      foreground_color=TEXT,
                                      cursor_color=ACCENT,
                                      hint_text_color=SUBTEXT,
                                      padding=[dp(10), dp(8), dp(10), dp(6)])
        self.search_input.bind(on_text_validate=lambda *_: self.do_search())
        search_btn = RoundedButton(text="搜索", font_size=sp(13), radius=10,
                                   size_hint_x=None, width=dp(64))
        search_btn.bind(on_release=lambda *_: self.do_search())
        daily_btn = RoundedButton(text="推荐", bg=ACCENT, font_size=sp(13),
                                  radius=10, size_hint_x=None, width=dp(64))
        daily_btn.bind(on_release=lambda *_: self.refresh_daily())
        search_row.add_widget(self.search_input)
        search_row.add_widget(search_btn)
        search_row.add_widget(daily_btn)
        box.add_widget(search_row)

        self.online_head = make_label("每日推荐", size=sp(15), bold=True)
        self.online_head.size_hint_y = None
        self.online_head.height = dp(26)
        box.add_widget(self.online_head)

        self.online_scroll, self.online_box = self._make_scroll()
        box.add_widget(self.online_scroll)
        return box

    def _build_likes_view(self):
        box = BoxLayout(orientation="vertical", spacing=dp(8))
        bar = BoxLayout(size_hint_y=None, height=dp(36), spacing=dp(8))
        bar.add_widget(make_label("我喜欢的音乐", size=sp(15), bold=True))
        self.likes_count = make_label("", color=SUBTEXT, size=sp(12), halign="right")
        bar.add_widget(self.likes_count)
        box.add_widget(bar)
        self.likes_scroll, self.likes_box = self._make_scroll()
        box.add_widget(self.likes_scroll)
        return box

    # ----------------------------- 标签切换 -----------------------------
    def switch_tab(self, name):
        self.tab_local.active = name == "local"
        self.tab_online.active = name == "online"
        self.tab_likes.active = name == "likes"
        view = {"local": self.local_view,
                "online": self.online_view,
                "likes": self.likes_view}[name]
        self.content.clear_widgets()
        self.content.add_widget(view)
        if name == "likes":
            self.rebuild_likes()

    # ----------------------------- 本地音乐 -----------------------------
    def _request_permissions(self):
        try:
            from android.permissions import request_permissions, Permission
            perms = [Permission.READ_EXTERNAL_STORAGE]
            media = getattr(Permission, "READ_MEDIA_AUDIO", None)
            if media:
                perms.append(media)
            request_permissions(perms, self._on_permissions)
        except Exception as exc:
            self.set_status("无法申请权限：%s" % exc)

    def _on_permissions(self, permissions, grants):
        granted = all(grants) if grants else False
        Clock.schedule_once(lambda dt: self.set_status(
            "已获得音乐读取权限" if granted else "未获得读取权限，可在系统设置中开启"), 0)
        if granted:
            Clock.schedule_once(lambda dt: self.refresh_local(autoplay=True), 0.4)

    def default_music_dirs(self):
        if platform == "android":
            candidates = [
                "/storage/emulated/0/Music",
                "/storage/emulated/0/Songs",
                "/storage/emulated/0/Download",
                "/sdcard/Music",
            ]
        else:
            home = Path.home()
            base = Path(__file__).resolve().parent
            candidates = [str(home / "Music"), str(home / "music"),
                          str(base / "music"), str(base)]
        candidates.append(self.cache_dir)
        seen, dirs = set(), []
        for p in candidates:
            if p and os.path.isdir(p) and p not in seen:
                seen.add(p)
                dirs.append(p)
        return dirs

    @staticmethod
    def scan_dirs(dirs):
        found = []
        for folder in dirs:
            base_depth = folder.rstrip(os.sep).count(os.sep)
            for root, subdirs, files in os.walk(folder):
                if root.count(os.sep) - base_depth >= 4:
                    subdirs[:] = []
                subdirs[:] = [d for d in subdirs
                              if not d.startswith(".")
                              and d not in ("Android", "LOST.DIR", "obb")]
                for name in files:
                    if os.path.splitext(name)[1].lower() in AUDIO_EXTS:
                        found.append(os.path.join(root, name))
                if len(found) >= MAX_TRACKS:
                    return found[:MAX_TRACKS]
        return found

    @staticmethod
    def make_track(path):
        stem = os.path.splitext(os.path.basename(path))[0].strip()
        title, artist = stem, ""
        for sep in (" - ", " – ", " — "):
            if sep in stem:
                left, right = stem.split(sep, 1)
                if left.strip() and right.strip():
                    artist, title = left.strip(), right.strip()
                    break
        meta = {"key": "local:" + online.path_hash(path),
                "title": title or stem, "artist": artist, "path": path,
                "duration": 0, "artwork": "", "url": ""}
        return meta

    def refresh_local(self, autoplay=False):
        playing_key = self.current_meta["key"] if self.current_meta else None
        paths = sorted(set(self.scan_dirs(self.default_music_dirs())))
        self.tracks = [self.make_track(p) for p in paths]
        self.local_keys = {t["path"]: t["key"] for t in self.tracks}
        self.rebuild_local()

        if playing_key:
            for i, t in enumerate(self.tracks):
                if t["key"] == playing_key:
                    self.highlight_local(i)
                    break

        self.count_label.text = "本地 %d" % len(self.tracks)
        if not self.tracks:
            self.set_status("本地没有歌曲：点「添加音乐」或到「在线」听每日推荐")
        elif autoplay and not self.playing:
            self.play_local(0)

    def rebuild_local(self):
        self.local_box.clear_widgets()
        if not self.tracks:
            empty = make_label("本地还没有歌曲\n\n点右上角「添加音乐」选择文件夹\n或切到「在线」听推荐",
                               color=SUBTEXT, size=sp(13), halign="center")
            empty.size_hint_y = None
            empty.height = dp(130)
            self.local_box.add_widget(empty)
            return
        for i, t in enumerate(self.tracks):
            row = SongRow(self, t["key"], "%d. %s" % (i + 1, t["title"]),
                          t["artist"], liked=t["key"] in self.likes)
            self.local_box.add_widget(row)

    # ----------------------------- 在线音乐 -----------------------------
    def refresh_daily(self):
        trace = getattr(online, "debug_trace", None)
        trace and trace("refresh_daily called")
        self.online_head.text = "每日推荐 · 加载中…"
        online.fetch_daily(self._on_daily, self._on_online_error)

    def _on_daily(self, result):
        tracks, genre = result
        trace = getattr(online, "debug_trace", None)
        trace and trace("_on_daily n=%d" % len(tracks))
        self.online_results = tracks
        self.daily_genre = genre
        self.online_head.text = "每日推荐 · %s" % genre
        self.rebuild_online()

    def do_search(self):
        query = (self.search_input.text or "").strip()
        if not query:
            self.set_status("先输入想搜的歌名或艺人")
            return
        self.online_head.text = "搜索「%s」· 加载中…" % query
        online.search(query, self._on_search, self._on_online_error)

    def _on_search(self, tracks):
        self.online_results = tracks
        query = self.search_input.text.strip()
        self.online_head.text = "搜索「%s」· %d 首" % (query, len(tracks))
        if not tracks:
            self.set_status("没搜到相关歌曲，换个关键词试试")
        self.rebuild_online()

    def _on_online_error(self, msg):
        self.online_head.text = "在线曲库连接失败"
        self.set_status("网络异常：%s" % msg[:80])

    def rebuild_online(self):
        self.online_box.clear_widgets()
        if not self.online_results:
            empty = make_label("暂时没有内容\n\n点「推荐」刷新每日推荐\n或在上方搜索想听的歌",
                               color=SUBTEXT, size=sp(13), halign="center")
            empty.size_hint_y = None
            empty.height = dp(130)
            self.online_box.add_widget(empty)
            return
        for t in self.online_results:
            cached = self.is_cached(t)
            row = SongRow(self, t["id"], t["title"], t["artist"],
                          liked=t["id"] in self.likes,
                          cacheable=True, cached=cached)
            self.online_box.add_widget(row)

    def is_cached(self, meta):
        return os.path.exists(os.path.join(self.cache_dir,
                                           online.cache_file_name(meta)))

    def cache_online(self, key):
        meta = self.find_meta(key)
        if not meta or not meta.get("url"):
            return
        if self.is_cached(meta):
            self.set_status("这首歌已经缓存过了")
            return
        self.set_status("正在缓存：%s" % meta["title"])
        online.cache_track(meta, self.cache_dir,
                           self._on_cached, self._on_cache_error)

    def _on_cached(self, path):
        self.set_status("已缓存到本地：%s" % os.path.basename(path))
        self.refresh_local()
        if self.tab_online.active:
            self.rebuild_online()

    def _on_cache_error(self, msg):
        self.set_status("缓存失败：%s" % msg[:80])

    # ----------------------------- 收藏 -----------------------------
    def find_meta(self, key):
        if self.current_meta and self.current_meta["key"] == key:
            return self.current_meta
        for pool in (self.tracks, self.online_results, list(self.likes.values())):
            for meta in pool:
                if meta["key"] == key:
                    return meta
        return self.likes.get(key)

    def toggle_like(self, key):
        meta = self.find_meta(key)
        if meta is None:
            return
        if key in self.likes:
            del self.likes[key]
            liked = False
        else:
            self.likes[key] = meta
            liked = True
        try:
            self.store.put("likes", data=self.likes)
        except Exception:
            pass
        self.set_status("已收藏" if liked else "已取消收藏")
        self.sync_all_hearts()

    def sync_all_hearts(self):
        for box in (self.local_box, self.online_box, self.likes_box):
            for row in box.children:
                if isinstance(row, SongRow):
                    row.sync_heart(row.key in self.likes)
        self.count_label.text = "♥ %d" % len(self.likes)

    def rebuild_likes(self):
        self.likes_box.clear_widgets()
        self.likes_count.text = "%d 首" % len(self.likes)
        self.count_label.text = "♥ %d" % len(self.likes)
        if not self.likes:
            empty = make_label("还没有收藏\n\n点歌曲右侧的 ♡ 喜欢一首歌\n喜欢的歌都会出现在这里",
                               color=SUBTEXT, size=sp(13), halign="center")
            empty.size_hint_y = None
            empty.height = dp(130)
            self.likes_box.add_widget(empty)
            return
        for key, meta in self.likes.items():
            cacheable = bool(meta.get("url"))
            row = SongRow(self, key, meta.get("title", ""), meta.get("artist", ""),
                          liked=True, cacheable=cacheable,
                          cached=cacheable and self.is_cached(meta))
            self.likes_box.add_widget(row)

    # ----------------------------- 播放 -----------------------------
    def play_by_key(self, key):
        if key.startswith("local:"):
            for i, t in enumerate(self.tracks):
                if t["key"] == key:
                    self.play_local(i)
                    return
            meta = self.likes.get(key)
            if meta:
                self._play_meta(meta, highlight=False)
        else:
            meta = self.find_meta(key)
            if meta:
                self._play_meta(meta)

    def play_local(self, index):
        if not (0 <= index < len(self.tracks)):
            return
        self._play_meta(self.tracks[index], highlight=True, index=index)

    def _play_meta(self, meta, highlight=False, index=-1):
        if not meta:
            return
        self._ending = False
        self.playing = False
        self._release_sound()

        # 在线歌曲：先缓存成本地 MP3 再播放（稳定 + 可离线）
        if meta.get("url") and not meta.get("path"):
            cached = os.path.join(self.cache_dir,
                                  online.cache_file_name(meta))
            if os.path.exists(cached):
                meta["path"] = cached
            else:
                self._buffer_and_play(meta)
                return

        self.current_meta = meta
        sound = self._load_sound(meta["path"])
        if sound is None:
            self.set_status("无法播放：%s" % meta["title"])
            return

        self.sound = sound
        try:
            self.duration = float(meta.get("duration") or sound.length or 0)
        except Exception:
            self.duration = 0.0

        sound.bind(state=self._on_sound_state)
        self._pos_base = 0.0
        self._pos_t0 = time.time()
        self.playing = True
        self.play_btn.text = "暂停"

        sound.play()

        self.now_title.text = meta["title"]
        self.now_artist.text = meta.get("artist") or "未知歌手"
        self.load_art(meta.get("artwork"))
        self.seek_slider.max = max(self.duration, 1.0)
        self.seek_slider.value = 0
        self.set_status("正在播放：%s - %s" % (meta["title"], self.now_artist.text))

        if highlight and index >= 0:
            self.highlight_local(index)
            if not self.tab_local.active:
                self.switch_tab("local")

    def load_art(self, artwork):
        """封面走自建 requests 线程下载到本地，不走 kivy 网络图片。"""
        trace = getattr(online, "debug_trace", None)
        if trace:
            trace("load_art enter")
        if not artwork:
            self.cover.source = str(ASSETS / "icon.png")
            return
        path = os.path.join(self.cache_dir, online.art_cache_path(artwork))
        if os.path.exists(path):
            trace and trace("load_art cached")
            self.cover.source = path
            return

        def done(result):
            if self.current_meta and self.current_meta.get("artwork") == artwork:
                self.cover.source = result

        trace and trace("load_art fetch")
        online.fetch_file(artwork, path, done, lambda msg: None)
        trace and trace("load_art spawned")

    def _buffer_and_play(self, meta):
        """下载整首歌后自动播放；重复点击会忽略。"""
        trace = getattr(online, "debug_trace", None)
        trace and trace("buffer enter")
        key = meta["key"]
        self._downloading = getattr(self, "_downloading", set())
        if key in self._downloading:
            self.set_status("正在缓冲：%s" % meta["title"])
            return
        self._downloading.add(key)
        self.current_meta = meta
        trace and trace("buffer meta set")
        self.now_title.text = meta["title"]
        self.now_artist.text = meta.get("artist") or "未知歌手"
        trace and trace("buffer labels")
        self.load_art(meta.get("artwork"))
        trace and trace("buffer art")
        self.seek_slider.max = max(float(meta.get("duration") or 1), 1.0)
        self.play_btn.text = "缓冲中…"
        self.set_status("缓冲中 0%% · %s" % meta["title"])
        trace and trace("buffer status")

        def done(path):
            self._downloading.discard(key)
            meta["path"] = path
            if self.current_meta and self.current_meta["key"] == key:
                self._play_meta(meta)
                if self.tab_online.active:
                    self.rebuild_online()

        def fail(msg):
            self._downloading.discard(key)
            if self.current_meta and self.current_meta["key"] == key:
                self.play_btn.text = "播放"
                self.set_status("缓冲失败：%s" % msg[:60])

        online.cache_track(meta, self.cache_dir, done, fail,
                           on_progress=self._on_buffer_progress)
        trace and trace("buffer spawned")

    def _on_buffer_progress(self, pct):
        if self.current_meta:
            self.set_status("缓冲中 %d%% · %s" % (pct, self.current_meta["title"]))

    @staticmethod
    def _load_sound(source):
        """桌面端：压缩格式用 ffpyplayer（sdl2 播 mp3 会崩），wav 用 sdl2。
        Android 一律走系统 MediaPlayer。"""
        if platform not in ("android", "ios"):
            ext = os.path.splitext(source)[1].lower()
            if ext != ".wav":
                try:
                    from kivy.core.audio.audio_ffpyplayer import SoundFFPy
                    return SoundFFPy(source=source)
                except Exception:
                    pass
        return SoundLoader.load(source)

    def _release_sound(self):
        if self.sound is None:
            return
        try:
            self.sound.unbind(state=self._on_sound_state)
        except Exception:
            pass
        try:
            if type(self.sound).__name__ == "SoundFFPy":
                # 只暂停保活，绝不 unload（销毁会崩溃）
                self.sound.stop()
                _RETIRED_FFPY.append(self.sound)
            else:
                self.sound.stop()
                self.sound.unload()
        except Exception:
            pass
        self.sound = None

    def highlight_local(self, index):
        """本地列表高亮 + 平铺滚动到可见位置（简化：仅重建）。"""
        for row in self.local_box.children:
            if isinstance(row, SongRow):
                row.sync_heart(row.key in self.likes)

    def toggle_play(self):
        if self.current_meta is None:
            if self.tracks:
                self.play_local(0)
            elif self.online_results:
                self._play_meta(self.online_results[0])
            else:
                self.refresh_daily()
                self.switch_tab("online")
            return
        if self.playing:
            self.pause()
        elif self.sound is not None:
            self.resume()
        else:
            self._play_meta(self.current_meta)

    def pause(self):
        if not self.playing:
            return
        self._pos_base = self._current_pos()
        self.playing = False
        if self.sound:
            try:
                self.sound.stop()
            except Exception:
                pass
        self.play_btn.text = "播放"
        self.set_status("已暂停")

    def resume(self):
        if self.playing or self.sound is None:
            return
        self._pos_t0 = time.time()
        self.playing = True
        self.sound.play()
        if self._pos_base > 0.5:
            try:
                self.sound.seek(self._pos_base)
            except Exception:
                self._pos_base = 0.0
        self.play_btn.text = "暂停"
        self.set_status("继续播放")

    def next_track(self):
        pool, index = self._current_queue()
        if not pool:
            return
        self.play_by_key(pool[(index + 1) % len(pool)]["key"])

    def prev_track(self):
        pool, index = self._current_queue()
        if not pool:
            return
        if self._current_pos() > 3:
            self.play_by_key(pool[index]["key"])
            return
        self.play_by_key(pool[(index - 1) % len(pool)]["key"])

    def _current_queue(self):
        """返回当前播放队列和位置：本地优先，其次在线列表，最后收藏。"""
        if self.current_meta:
            key = self.current_meta["key"]
            for pool in (self.tracks, self.online_results, list(self.likes.values())):
                for i, meta in enumerate(pool):
                    if meta["key"] == key:
                        return pool, i
        if self.tracks:
            return self.tracks, 0
        if self.online_results:
            return self.online_results, 0
        return list(self.likes.values()), 0

    def seek_to(self, value):
        if self.sound is None:
            return
        value = max(0.0, min(value, self.duration or value))
        self._pos_base = value
        self._pos_t0 = time.time()
        try:
            self.sound.seek(value)
        except Exception:
            pass

    def _current_pos(self):
        if not self.playing or self.sound is None:
            return self._pos_base
        elapsed = time.time() - self._pos_t0
        timer = self._pos_base + elapsed
        try:
            pos = self.sound.get_pos()
        except Exception:
            pos = None
        if pos is None or pos < 0:
            return timer
        if pos + 1.0 < self._pos_base or (pos == 0 and elapsed > 0.5):
            return timer
        return pos

    def _on_sound_state(self, instance, state):
        if state == "stop" and self.playing and instance is self.sound:
            Clock.schedule_once(lambda dt: self._on_track_end(), 0.1)

    def _on_track_end(self):
        if not self.playing or self._ending:
            return
        self._ending = True
        self.playing = False
        self.next_track()

    def _tick(self, dt):
        if self.sound is None:
            return
        pos = self._current_pos()
        if self.playing and self.duration and pos >= self.duration - 0.2:
            self._on_track_end()
            return
        if not self.seek_slider.dragging:
            self.seek_slider.max = max(self.duration, 1.0)
            self.seek_slider.value = min(pos, max(self.duration, 1.0))
        self.pos_label.text = fmt_time(pos)
        self.dur_label.text = fmt_time(self.duration) if self.duration else "--:--"

    # ----------------------------- 其他 -----------------------------
    def set_status(self, text):
        if hasattr(self, "status_label"):
            self.status_label.text = text

    def open_folder_picker(self):
        dirs = self.default_music_dirs()
        start = dirs[0] if dirs else (
            "/storage/emulated/0" if platform == "android" else str(Path.home()))

        chooser = FileChooserListView(path=start, dirselect=True)
        box = BoxLayout(orientation="vertical", spacing=dp(8))
        box.add_widget(chooser)

        buttons = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        cancel = RoundedButton(text="取消", radius=12)
        confirm = RoundedButton(text="添加这个文件夹", bg=ACCENT, radius=12)
        buttons.add_widget(cancel)
        buttons.add_widget(confirm)
        box.add_widget(buttons)

        popup = Popup(title="选择音乐文件夹", content=box, size_hint=(0.95, 0.9),
                      title_color=TEXT, separator_color=ACCENT,
                      background_color=(0.06, 0.07, 0.1, 1))
        cancel.bind(on_release=popup.dismiss)

        def do_add(*_):
            selection = chooser.selection
            popup.dismiss()
            if not selection:
                return
            folder = selection[0]
            added = [p for p in sorted(self.scan_dirs([folder]))
                     if p not in {t["path"] for t in self.tracks}]
            self.tracks.extend(self.make_track(p) for p in added)
            self.local_keys = {t["path"]: t["key"] for t in self.tracks}
            self.rebuild_local()
            self.count_label.text = "本地 %d" % len(self.tracks)
            self.set_status("已添加 %d 首歌曲" % len(added)
                            if added else "该文件夹里没有音频文件")

        confirm.bind(on_release=do_add)
        popup.open()

    def on_stop(self):
        self._release_sound()
        # 保活的 ffpyplayer 对象随进程退出释放，不做 unload


if __name__ == "__main__":
    MusicApp().run()
    # 跳过解释器收尾，避免 ffpyplayer 本地对象在退出时崩溃
    os._exit(0)
