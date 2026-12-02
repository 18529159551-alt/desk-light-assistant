import asyncio
import contextlib
import ctypes
import os
import re
import threading
import unicodedata
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import PureWindowsPath

import win32api
import win32con
import win32gui
import win32process
import win32ts
from pywintypes import error as Win32Error
from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MediaManager
from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus

from .browser_playback import BROWSER_EXES, BrowserActivity
from .rules import Activity

GAME_WORDS = ("genshin", "yuanshen.exe", "valorant", "cs2.exe", "overwatch", "minecraft", "honkaistarrail",
              "wutheringwaves", "league of legends", "rocketleague", "eldenring", "steamapps\\common\\")
WORK_EXES = {"code.exe", "winword.exe", "excel.exe", "powerpnt.exe", "pycharm64.exe", "idea64.exe",
             "devenv.exe", "windowsterminal.exe", "notepad.exe", "obsidian.exe", "wps.exe", "typora.exe"}
CALL_EXES = {"zoom.exe", "teams.exe", "ms-teams.exe", "voovmeeting.exe", "wemeetapp.exe"}
COURSE_CLUES = ("网课", "课程", "公开课", "讲座", "教程", "教学", "高等数学",
                "online course", "lecture", "tutorial")
OTHER_VIDEO_CLUES = (
    "新闻", "时事", "热点", "快讯", "时评", "资讯", "采访", "报道", "短视频", "预告", "片段", "剪辑",
    "混剪", "集锦", "速看", "解说", "影评", "幕后", "盘点", "推荐", "花絮", "访谈", "综艺", "纪录片",
    "直播回放", "生活记录", "游戏实况", "播客", "评测", "原声", "配乐", "vlog", "trailer", "recap",
    "观后反应", "观影反应", "首看反应", "反应视频", "陪看", "边看边聊", "documentary",
)
FILM_CLUES = ("电影", "院线正片", "电视剧", "连续剧", "剧集", "韩剧", "日剧", "美剧", "英剧", "港剧",
              "网剧", "full movie", "feature film", "tv series")
EPISODE_CLUES = re.compile(r"第\s*[0-9一二两三四五六七八九十百零]+\s*集|\bs\d{1,2}e\d{1,3}\b")
WORK_NAME = re.compile(r"《[^《》]+》")
COMPLETE_RELEASE = re.compile(r"全\s*[0-9零〇一二两三四五六七八九十百]+\s*集|全集|完整版|全片|正片")
RELEASE_EDITION = re.compile(r"[未无][删刪][减減](?:版)?|导演版|加长版|未分级版|足本|uncut|director.s cut")
RELEASE_FORMAT = re.compile(
    r"中字|字幕|双语|國配|国配|蓝光|藍光|原盘|原盤|超清|高清|"
    r"(?<![a-z0-9])(?:4k|720p|1080p|1440p|2160p|4320p|hdr|uhd|blu-ray|remux)(?![a-z0-9])"
)
RELEASE_REACTION_TAG = re.compile(r"(?<=未删减|无删减|未刪減|無刪減|完整版)reaction(?=$|[\s_\-—|])")
MIN_FILM_SECONDS = 20 * 60


def looks_like_film(title, media_title):
    labels = tuple(unicodedata.normalize("NFKC", label).casefold() for label in (title, media_title))
    release_labels = tuple(WORK_NAME.sub(" ", label).replace("导演剪辑版", "导演版") for label in labels)
    editorial = " ".join(release_labels)
    if any(clue in " ".join(labels) for clue in COURSE_CLUES) or any(clue in editorial for clue in OTHER_VIDEO_CLUES):
        return False
    for label, description in zip(labels, release_labels):
        if "reaction" in description and (
            not (WORK_NAME.search(label) and COMPLETE_RELEASE.search(description))
            or "reaction" in RELEASE_REACTION_TAG.sub("", description)
        ):
            return False

    named = any(WORK_NAME.search(label) for label in labels)
    full_release = COMPLETE_RELEASE.search(editorial) or RELEASE_EDITION.search(editorial)
    return bool(any(clue in editorial for clue in FILM_CLUES) or EPISODE_CLUES.search(editorial)
                or named and full_release and RELEASE_FORMAT.search(editorial))


@dataclass(frozen=True)
class AppSignals:
    executable: str = ""
    title: str = ""
    media: bool = False
    fullscreen: bool = False
    rule: str = "desktop"
    media_title: str = ""
    duration_seconds: float = 0.0
    page_title: str = ""
    media_context: str = ""

    @property
    def full_length_playback(self):
        return self.media and self.fullscreen and self.duration_seconds > MIN_FILM_SECONDS


@dataclass(frozen=True)
class MediaPlayback:
    playing: bool = False
    title: str = ""
    duration_seconds: float = 0.0


def classify(executable, title, media, fullscreen, extra_games="", *, media_title="", duration_seconds=0):
    exe = PureWindowsPath(executable).name.casefold()
    path = executable.casefold()
    text = title.casefold()
    game_names = {item.strip().casefold() for item in extra_games.replace("；", ";").replace(",", ";").split(";")}
    if (exe and (exe in game_names or any(word in path for word in GAME_WORDS))) or (
        not exe and text.strip() in {"原神", "genshin impact"}
    ):
        return "game"
    if (media and fullscreen and duration_seconds > MIN_FILM_SECONDS
            and looks_like_film(title, media_title)):
        return "film"
    if media and fullscreen and any(clue in f"{text} {media_title.casefold()}" for clue in COURSE_CLUES):
        return "work"
    if exe in CALL_EXES:
        return "call"
    if exe in WORK_EXES:
        return "work"
    if exe in {"sumatrapdf.exe", "kindle.exe", "calibre.exe", "acrord32.exe"}:
        return "reading"
    return "desktop"


class LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("tick", wintypes.DWORD)]


def idle_seconds():
    sample = LastInput(ctypes.sizeof(LastInput), 0)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(sample)):
        return ((ctypes.windll.kernel32.GetTickCount() - sample.tick) & 0xFFFFFFFF) // 1000
    return 0


def window_is_fullscreen(hwnd):
    monitor = win32api.MonitorFromWindow(hwnd, 2)
    bounds = win32api.GetMonitorInfo(monitor)["Monitor"]
    rect = win32gui.GetWindowRect(hwnd)
    if any(abs(actual - expected) > 3 for actual, expected in zip(rect, bounds)):
        return False
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    return style & win32con.WS_CAPTION != win32con.WS_CAPTION


class WindowsActivity:
    DISPLAY_GUID = uuid.UUID("2b84c20e-ad23-4ddf-93db-05ffbd7efca5").bytes_le

    def __init__(self):
        self.window = None
        self.display_off = False
        self.locked = False
        self.sleeping = False
        self.received_display_events = False
        self.registered_session = False
        self.registered_display = False
        self.monitor_thread = None
        self.ready = threading.Event()
        self.media_manager = None
        self.browser = BrowserActivity()
        self.kind = "desktop"
        self.signals = AppSignals()

    def start(self):
        self.browser.start()
        self.monitor_thread = threading.Thread(target=self._listen, name="windows-light-activity", daemon=True)
        self.monitor_thread.start()

    def set_browser_enabled(self, enabled):
        self.browser.set_enabled(enabled)
        if not enabled and self.signals.executable.casefold() in BROWSER_EXES:
            self.kind = "desktop"
            self.signals = AppSignals()

    def close(self):
        self.browser.close()
        if self.window:
            with contextlib.suppress(win32gui.error):
                win32gui.PostMessage(self.window, win32con.WM_CLOSE, 0, 0)

    def _dispatch(self, hwnd, message, wparam, lparam):
        if message == 0x02B1:
            if wparam in (7, 8):
                self.locked = wparam == 7
        elif message == win32con.WM_POWERBROADCAST:
            if wparam == 0x8013 and lparam:
                header = ctypes.string_at(lparam, 24)
                if header[:16] == self.DISPLAY_GUID and int.from_bytes(header[16:20], "little") >= 4:
                    self.display_off = int.from_bytes(header[20:24], "little") == 0
                    self.received_display_events = True
            elif wparam == 4:
                self.sleeping = True
            elif wparam in (7, 18):
                self.sleeping = False
            return 1
        elif message == win32con.WM_CLOSE and self.registered_session:
            with contextlib.suppress(Win32Error):
                win32ts.WTSUnRegisterSessionNotification(hwnd)
        elif message == win32con.WM_DESTROY:
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def _listen(self):
        notification = None
        try:
            cls = win32gui.WNDCLASS()
            cls.hInstance = win32api.GetModuleHandle(None)
            cls.lpszClassName = f"DeskLightEvents{os.getpid()}"
            cls.lpfnWndProc = self._dispatch
            win32gui.RegisterClass(cls)
            self.window = win32gui.CreateWindow(cls.lpszClassName, "", 0, 0, 0, 0, 0, 0, 0, cls.hInstance, None)
            try:
                win32ts.WTSRegisterSessionNotification(self.window, 0)
                self.registered_session = True
            except Win32Error:
                pass
            user32 = ctypes.windll.user32
            register = user32.RegisterPowerSettingNotification
            register.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            register.restype = wintypes.HANDLE
            guid = ctypes.create_string_buffer(self.DISPLAY_GUID)
            notification = register(self.window, guid, 0)
            self.registered_display = bool(notification)
            self.ready.set()
            win32gui.PumpMessages()
        finally:
            self.ready.set()
            if notification:
                unregister = ctypes.windll.user32.UnregisterPowerSettingNotification
                unregister.argtypes = [wintypes.HANDLE]
                unregister(notification)
            self.window = None

    async def _media_playback(self, exe, *, fullscreen):
        if not exe:
            return MediaPlayback()
        try:
            if self.media_manager is None:
                async with asyncio.timeout(2):
                    self.media_manager = await MediaManager.request_async()
            current = self.media_manager.get_current_session()
            if not current:
                return MediaPlayback()
            source = current.source_app_user_model_id.casefold()
            if exe.removesuffix(".exe") not in source:
                return MediaPlayback()
            playing = current.get_playback_info().playback_status == PlaybackStatus.PLAYING
        except Exception:
            return MediaPlayback()
        if not playing or not fullscreen:
            return MediaPlayback(playing)

        duration = 0.0
        with contextlib.suppress(Exception):
            timeline = current.get_timeline_properties()
            duration = (timeline.end_time - timeline.start_time).total_seconds()
        title = ""
        if duration > MIN_FILM_SECONDS:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(1.0):
                    info = await current.try_get_media_properties_async()
                title = " ".join(part for part in (info.title, info.subtitle, info.album_title) if part)[:300]
        return MediaPlayback(playing, title, duration)

    async def read(self, extra_games=""):
        hwnd = win32gui.GetForegroundWindow()
        if hwnd and win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid():
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                title = win32gui.GetWindowText(hwnd)
                executable = ""
                with contextlib.suppress(Win32Error):
                    process = win32api.OpenProcess(0x1000, False, pid)
                    try:
                        executable = win32process.GetModuleFileNameEx(process, 0)
                    finally:
                        process.Close()
                fullscreen = window_is_fullscreen(hwnd)
                exe = PureWindowsPath(executable).name
                browser = None
                if exe.casefold() in BROWSER_EXES:
                    browser = self.browser.active(exe.casefold(), title) if fullscreen else None
                    fullscreen = browser is not None
                    playback = (MediaPlayback(True, browser.media_title, browser.duration_seconds)
                                if browser else MediaPlayback())
                else:
                    playback = await self._media_playback(exe.casefold(), fullscreen=fullscreen)
                title = title[:200]
                self.kind = classify(
                    executable, title, playback.playing, fullscreen, extra_games,
                    media_title=playback.title, duration_seconds=playback.duration_seconds,
                )
                self.signals = AppSignals(
                    exe, title, playback.playing, fullscreen, self.kind, playback.title, playback.duration_seconds,
                    browser.title if browser else "", browser.context if browser else "",
                )
            except (OSError, win32api.error, win32gui.error):
                self.kind = "desktop"
                self.signals = AppSignals()
        return Activity(self.kind, self.locked, self.display_off or self.sleeping, idle_seconds())
