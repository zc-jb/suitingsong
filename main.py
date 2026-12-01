# -*- coding: utf-8 -*-
"""
随身听 —— 一个极简的本地音乐播放器

电脑上预览：      python main.py
打包成手机 APK：  buildozer android debug

启动后会自动扫描手机里的音乐文件夹并直接播放；
未授权时会提示，点「添加音乐」也可以手动选择目录。
"""

import os
import sys
import time
from pathlib import Path

# 电脑上预览时用 sdl2 音频后端（Android 会自动使用系统 MediaPlayer）
# 必须在导入 Kivy 之前设置，Kivy 只在首次导入时读取该配置
if sys.platform not in ("android", "ios"):
    os.environ.setdefault("KIVY_AUDIO", "sdl2")

# 电脑上预览时用手机竖屏尺寸
from kivy.config import Config

if sys.platform not in ("android", "ios"):
    Config.set("graphics", "width", "390")
    Config.set("graphics", "height", "780")

from kivy.app import App
from kivy.clock import Clock
from kivy.core.audio import SoundLoader
from kivy.core.text import LabelBase
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.slider import Slider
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
TEXT = (0.930, 0.940, 0.970, 1)
SUBTEXT = (0.580, 0.620, 0.720, 1)

# 中文字体：Kivy 自带字体没有汉字，这里替换成系统里的中文字体
FONT_CANDIDATES = [
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/system/fonts/NotoSansCJKsc-Regular.otf",
    "/system/fonts/NotoSansSC-Regular.otf",
    "/system/fonts/DroidSansFallback.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyh.ttf",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
]


def install_cjk_font():
    """把系统里的中文字体注册为 Kivy 默认字体，避免中文显示成方块。"""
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


def make_label(text="", color=TEXT, size=sp(15), bold=False, halign="left"):
    label = Label(text=text, color=color, font_size=size, bold=bold,
                  halign=halign, valign="middle")
    label.bind(size=lambda inst, val: setattr(inst, "text_size", (val[0], None)))
    return label


class RoundedButton(Button):
    """扁平圆角按钮。"""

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


class SongRow(RoundedButton):
    """播放列表里的一行。"""

    active = BooleanProperty(False)

    def __init__(self, index, track, **kwargs):
        super().__init__(text="%d.  %s" % (index + 1, track["title"]),
                         halign="left", valign="middle", font_size=sp(15),
                         size_hint_y=None, height=dp(56), radius=12, **kwargs)
        self.index = index
        self.bind(width=self._resize, active=self._paint)
        self._resize()

    def _resize(self, *_):
        self.text_size = (max(self.width - dp(28), dp(60)), None)

    def _paint(self, *_):
        self._bg = ACCENT if self.active else BTN
        self._color.rgba = self._bg
        self.color = (1, 1, 1, 1) if self.active else TEXT


class SeekSlider(Slider):
    """拖动结束才跳转，避免边拖边 seek 卡顿。"""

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

    def build(self):
        self.title = APP_NAME
        Window.clearcolor = BG

        self.tracks = []
        self.current = -1
        self.sound = None
        self.playing = False
        self.duration = 0.0
        self._pos_base = 0.0
        self._pos_t0 = 0.0
        self._ending = False

        self.root_box = self._build_ui()
        Clock.schedule_interval(self._tick, 0.25)

        if platform == "android":
            self._request_permissions()

        Clock.schedule_once(lambda dt: self.startup_scan(), 0.4)
        return self.root_box

    # ----------------------------- 界面 -----------------------------
    def _build_ui(self):
        root = BoxLayout(orientation="vertical",
                         padding=[dp(16), dp(12), dp(16), dp(12)],
                         spacing=dp(12))

        # 顶部标题
        head = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        head.add_widget(make_label(APP_NAME, size=sp(24), bold=True))
        self.count_label = make_label("0 首", color=SUBTEXT, size=sp(13), halign="right")
        self.count_label.size_hint_x = None
        self.count_label.width = dp(70)
        head.add_widget(self.count_label)
        root.add_widget(head)

        # 正在播放卡片
        card = BoxLayout(orientation="vertical", size_hint_y=None,
                         height=dp(240), padding=dp(14), spacing=dp(6))
        with card.canvas.before:
            Color(*CARD)
            card._rect = RoundedRectangle(pos=card.pos, size=card.size,
                                          radius=[dp(22)])
        card.bind(pos=lambda inst, val: setattr(inst._rect, "pos", val),
                  size=lambda inst, val: setattr(inst._rect, "size", val))

        cover = Image(source=str(ASSETS / "icon.png"), size_hint=(None, None),
                      size=(dp(72), dp(72)), fit_mode="contain")
        cover.pos_hint = {"center_x": 0.5}
        card.add_widget(cover)
        self.now_title = make_label("等待播放", size=sp(19), bold=True, halign="center")
        self.now_title.shorten = True
        self.now_title.shorten_from = "right"
        self.now_title.max_lines = 1
        card.add_widget(self.now_title)

        self.now_artist = make_label("把歌曲放进手机的音乐文件夹即可", color=SUBTEXT,
                                     size=sp(12), halign="center")
        card.add_widget(self.now_artist)

        self.seek_slider = SeekSlider(size_hint_y=None, height=dp(32))
        card.add_widget(self.seek_slider)

        times = BoxLayout(size_hint_y=None, height=dp(20))
        self.pos_label = make_label("0:00", color=SUBTEXT, size=sp(12))
        self.dur_label = make_label("0:00", color=SUBTEXT, size=sp(12), halign="right")
        times.add_widget(self.pos_label)
        times.add_widget(self.dur_label)
        card.add_widget(times)
        root.add_widget(card)

        # 播放控制
        controls = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(10))
        prev_btn = RoundedButton(text="上一首", font_size=sp(15), radius=16)
        prev_btn.bind(on_release=lambda *_: self.prev_track())
        self.play_btn = RoundedButton(text="播放", bg=ACCENT, font_size=sp(17),
                                      bold=True, radius=16)
        self.play_btn.bind(on_release=lambda *_: self.toggle_play())
        next_btn = RoundedButton(text="下一首", font_size=sp(15), radius=16)
        next_btn.bind(on_release=lambda *_: self.next_track())
        controls.add_widget(prev_btn)
        self.play_btn.size_hint_x = 1.4
        controls.add_widget(self.play_btn)
        controls.add_widget(next_btn)
        root.add_widget(controls)

        # 列表标题 + 操作
        list_head = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(8))
        list_head.add_widget(make_label("播放列表", size=sp(16), bold=True))
        add_btn = RoundedButton(text="添加音乐", font_size=sp(13), radius=12,
                                size_hint_x=None, width=dp(92))
        add_btn.bind(on_release=lambda *_: self.open_folder_picker())
        refresh_btn = RoundedButton(text="刷新", font_size=sp(13), radius=12,
                                    size_hint_x=None, width=dp(62))
        refresh_btn.bind(on_release=lambda *_: self.refresh())
        list_head.add_widget(add_btn)
        list_head.add_widget(refresh_btn)
        root.add_widget(list_head)

        # 播放列表
        self.scroll = ScrollView(bar_width=dp(3))
        self.list_box = GridLayout(cols=1, spacing=dp(8), size_hint_y=None)
        self.list_box.bind(minimum_height=self.list_box.setter("height"))
        self.scroll.add_widget(self.list_box)
        root.add_widget(self.scroll)

        self.status_label = make_label("", color=SUBTEXT, size=sp(11))
        self.status_label.size_hint_y = None
        self.status_label.height = dp(18)
        root.add_widget(self.status_label)

        self._rebuild_list()
        return root

    # ----------------------------- 权限 -----------------------------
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
            Clock.schedule_once(lambda dt: self.refresh(autoplay=True), 0.4)

    # ----------------------------- 音乐库 -----------------------------
    @staticmethod
    def default_music_dirs():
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
        return [p for p in candidates if os.path.isdir(p)]

    @staticmethod
    def scan_dirs(dirs):
        found = []
        for folder in dirs:
            if not folder or not os.path.isdir(folder):
                continue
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
        for sep in (" - ", " – ", " — ", "-"):
            if sep in stem:
                left, right = stem.split(sep, 1)
                if left.strip() and right.strip():
                    artist, title = left.strip(), right.strip()
                    break
        return {"path": path, "title": title or stem, "artist": artist}

    def startup_scan(self):
        self.set_status("正在扫描手机里的音乐…")
        self.refresh(autoplay=True)

    def refresh(self, autoplay=False):
        playing_path = self.tracks[self.current]["path"] if 0 <= self.current < len(self.tracks) else None
        paths = self.scan_dirs(self.default_music_dirs())
        paths = sorted(set(paths))
        self.tracks = [self.make_track(p) for p in paths]
        self._rebuild_list()

        if playing_path:
            for i, track in enumerate(self.tracks):
                if track["path"] == playing_path:
                    self._highlight(i)
                    break
        self.count_label.text = "%d 首" % len(self.tracks)

        if not self.tracks:
            self.set_status("没有找到歌曲：把音乐放进手机的 Music 文件夹，或点「添加音乐」")
            return

        self.set_status("找到 %d 首歌曲" % len(self.tracks))
        if autoplay and not self.playing:
            self.play_index(0)

    def add_folder(self, folder):
        paths = self.scan_dirs([folder])
        existing = {t["path"] for t in self.tracks}
        added = [p for p in sorted(paths) if p not in existing]
        self.tracks.extend(self.make_track(p) for p in added)
        if added:
            self._rebuild_list()
            self.count_label.text = "%d 首" % len(self.tracks)
            if self.current < 0:
                self._highlight(0)
        return len(added)

    # ----------------------------- 播放 -----------------------------
    def _release_sound(self):
        if self.sound is None:
            return
        try:
            self.sound.unbind(state=self._on_sound_state)
        except Exception:
            pass
        try:
            self.sound.stop()
            self.sound.unload()
        except Exception:
            pass
        self.sound = None

    def play_index(self, index, start=0.0):
        if not (0 <= index < len(self.tracks)):
            return
        track = self.tracks[index]
        self._ending = False
        self.playing = False
        self._release_sound()

        sound = SoundLoader.load(track["path"])
        if sound is None:
            self.set_status("无法播放：%s（格式不受支持）" % track["title"])
            return

        self.sound = sound
        self.current = index
        try:
            self.duration = float(sound.length or 0)
        except Exception:
            self.duration = 0.0

        sound.bind(state=self._on_sound_state)
        self._pos_base = max(0.0, start)
        self._pos_t0 = time.time()
        self.playing = True
        self.play_btn.text = "暂停"

        sound.play()
        if start > 0:
            try:
                sound.seek(start)
            except Exception:
                pass

        self.now_title.text = track["title"]
        self.now_artist.text = track["artist"] or "未知歌手"
        self.seek_slider.max = max(self.duration, 1.0)
        self.seek_slider.value = self._pos_base
        self._highlight(index)
        self.set_status("正在播放：%s" % track["title"])

    def toggle_play(self):
        if not self.tracks:
            self.open_folder_picker()
            return
        if self.playing:
            self.pause()
        elif self.sound is not None:
            self.resume()
        else:
            self.play_index(self.current if self.current >= 0 else 0)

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
        if not self._can_seek(self.sound):
            # 电脑预览用的 sdl2 后端不支持定位，只能从头继续
            self._pos_base = 0.0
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

    @staticmethod
    def _can_seek(sound):
        return sound is not None and type(sound).__name__ != "SoundSDL2"

    def next_track(self):
        if not self.tracks:
            return
        self.play_index((self.current + 1) % len(self.tracks))

    def prev_track(self):
        if not self.tracks:
            return
        if self._current_pos() > 3:
            self.play_index(self.current, 0)
            return
        self.play_index((self.current - 1) % len(self.tracks))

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
            # 后端拿不到真实播放位置（或还没跟上 seek），用计时器兜底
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
        if self.tracks:
            self.play_index((self.current + 1) % len(self.tracks))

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

    # ----------------------------- 列表 -----------------------------
    def _rebuild_list(self):
        self.list_box.clear_widgets()
        if not self.tracks:
            empty = make_label("还没有歌曲\n\n把音乐放进手机的 Music 文件夹\n或点右上角「添加音乐」选择文件夹",
                               color=SUBTEXT, size=sp(13), halign="center")
            empty.size_hint_y = None
            empty.height = dp(130)
            self.list_box.add_widget(empty)
            return
        for i, track in enumerate(self.tracks):
            row = SongRow(i, track)
            row.bind(on_release=lambda inst: self.play_index(inst.index))
            if i == self.current:
                row.active = True
            self.list_box.add_widget(row)

    def _highlight(self, index):
        for row in self.list_box.children:
            if isinstance(row, SongRow):
                row.active = (row.index == index)

    # ----------------------------- 其他 -----------------------------
    def set_status(self, text):
        if hasattr(self, "status_label"):
            self.status_label.text = text

    def open_folder_picker(self):
        dirs = self.default_music_dirs()
        if dirs:
            start = dirs[0]
        else:
            start = "/storage/emulated/0" if platform == "android" else str(Path.home())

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
            count = self.add_folder(selection[0])
            self.set_status("已添加 %d 首歌曲" % count if count else "该文件夹里没有音频文件")

        confirm.bind(on_release=do_add)
        popup.open()

    def on_stop(self):
        self._release_sound()


if __name__ == "__main__":
    MusicApp().run()
