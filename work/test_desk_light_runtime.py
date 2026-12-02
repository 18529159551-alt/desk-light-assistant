import asyncio
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import win32con

from desk_light.activity import AppSignals, PlaybackStatus, WindowsActivity, classify, window_is_fullscreen
from desk_light.browser_playback import BrowserActivity, EXTENSION_ORIGIN, STATUS_PATH, URL_PATH, WATCH_PATH
from desk_light.commands import predict_media
from desk_light.rules import Activity, Config, Weather, scene_values
from desk_light.runtime import Coordinator


UPLOADED_SERIES = "2026科幻美剧《银翼杀手2099》全8集 超清未删减reaction"


class Lamp:
    def __init__(self):
        self.values = {"power": 1, "brightness": 33, "temperature": 3500}
        self.writes = []

    async def refresh(self):
        return dict(self.values)

    async def apply(self, values):
        self.writes.append(dict(values))
        self.values.update(values)
        return dict(self.values)


class Desktop:
    def __init__(self):
        self.sample = Activity(kind="work")
        self.signals = AppSignals("code.exe", "Python", False, False, "work")

    async def read(self, _games):
        return self.sample

    def start(self):
        pass

    def set_browser_enabled(self, enabled):
        self.browser_enabled = enabled


class ActivityTest(unittest.TestCase):
    def test_media_model_receives_page_context_only_after_playback_gate(self):
        signals = AppSignals("msedge.exe", "Edge 窗口标题", True, True, "desktop", duration_seconds=1440,
                             page_title="薄明色夜 05", media_context="简介：少女走进遗迹。类型：动画。")
        with patch("desk_light.commands.local_json", return_value={"kind": "正片"}) as model:
            self.assertEqual(predict_media("qwen3.5:0.8b", replace(signals, duration_seconds=1200)), "desktop")
            self.assertEqual(predict_media("qwen3.5:0.8b", replace(signals, fullscreen=False)), "desktop")
            model.assert_not_called()
            self.assertEqual(predict_media("qwen3.5:0.8b", signals), "film")
            self.assertEqual(json.loads(model.call_args.args[2]),
                             {"标题": signals.page_title, "页面信息": signals.media_context})

    def test_film_requires_fullscreen_playback_duration_and_content_evidence(self):
        self.assertEqual(classify("chrome.exe", "哔哩哔哩", False, False), "desktop")
        for playing, fullscreen, duration in ((True, False, 5400), (False, True, 5400),
                                              (True, True, 1200), (True, True, 0),
                                              (True, True, float("nan"))):
            with self.subTest(playing=playing, fullscreen=fullscreen, duration=duration):
                self.assertNotEqual(
                    classify("chrome.exe", "电影正片", playing, fullscreen, duration_seconds=duration), "film")
        self.assertEqual(classify("chrome.exe", "哔哩哔哩", True, True, duration_seconds=5400), "desktop")
        self.assertEqual(classify("chrome.exe", "哔哩哔哩", True, True,
                                  media_title="无间道 电影完整版", duration_seconds=5400), "film")
        self.assertEqual(classify("chrome.exe", "电影正片", True, True,
                                  duration_seconds=1200.25), "film")
        self.assertEqual(classify("chrome.exe", "个人上传 · 山河故事 第12集", True, True,
                                  duration_seconds=2520), "film")
        self.assertEqual(classify(r"C:\steamapps\common\Game\game.exe", "", False, True), "game")
        self.assertEqual(classify("example.exe", "", False, False, "EXAMPLE.exe"), "game")

    def test_courses_news_and_clips_do_not_pass_the_film_gate(self):
        titles = ("电影摄影公开课 第12集", "电影行业新闻 · 本周报道", "电视剧解说 · 完整版",
                  "生活记录 第13集 · B站视频", "剧情预告 · 电视剧")
        for title in titles:
            with self.subTest(title=title):
                self.assertNotEqual(classify("chrome.exe", title, True, True, duration_seconds=3000), "film")
        self.assertEqual(classify("chrome.exe", "高等数学网课", True, True, duration_seconds=3000), "work")

    def test_full_series_with_appended_reaction_keyword_is_eligible(self):
        title = f"{UPLOADED_SERIES}_哔哩哔哩_bilibili - 个人 - Microsoft Edge"
        signals = AppSignals("msedge.exe", title, True, True, "film", UPLOADED_SERIES, 6752)
        self.assertTrue(signals.full_length_playback)
        self.assertEqual(classify("msedge.exe", title, True, True, media_title=UPLOADED_SERIES,
                                  duration_seconds=6752), "film")
        self.assertFalse(replace(signals, fullscreen=False).full_length_playback)
        self.assertFalse(replace(signals, duration_seconds=1200).full_length_playback)

    def test_named_releases_are_recognized_without_literal_movie_keyword(self):
        for title in (
            "4K超清《釜山行》韩语中字 未删减版_哔哩哔哩_bilibili",
            "《十二怒汉》英语中字 导演剪辑版",
            "《新闻记者》高清 双语字幕 完整版",
            "《老无所依》蓝光原盘 加长版",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify("msedge.exe", title, True, True, duration_seconds=9157), "film")

    def test_release_packaging_does_not_turn_other_videos_into_films(self):
        for title in (
            "4K《釜山行》韩语中字 未删减版 观影反应",
            "《复仇者联盟5》4K 中英字幕 终极预告",
            "《高等数学》4K 未删减版 网课",
            "4K超清 运动会未删减版",
            "《我们的一天》4K 高清",
        ):
            with self.subTest(title=title):
                self.assertEqual(classify("msedge.exe", title, True, True, duration_seconds=9157),
                                 "work" if "网课" in title else "desktop")

    def test_reaction_and_commentary_are_still_excluded(self):
        titles = (
            "美剧《银翼杀手2099》第1集 REACTION",
            "美剧《银翼杀手2099》全8集 reaction",
            "首看reaction 美剧《银翼杀手2099》全8集 未删减reaction",
            "美剧《银翼杀手2099》全8集 超清未删减reaction 解说",
            "美剧《银翼杀手2099》全8集 超清未删减reaction 观后反应",
            "美剧《银翼杀手2099》 未删减reaction",
            "美剧 全8集 未删减reaction",
        )
        for title in titles:
            with self.subTest(title=title):
                self.assertNotEqual(classify("msedge.exe", title, True, True, duration_seconds=6752), "film")
        self.assertNotEqual(classify("msedge.exe", "美剧《银翼杀手2099》全8集 超清未删减reaction", True, True,
                                     media_title="剧情 reaction · 第1集", duration_seconds=6752), "film")

    def test_recognizes_chinese_genshin_process_and_exact_title_without_process_access(self):
        self.assertEqual(classify(r"C:\Games\Genshin Impact Game\YuanShen.exe", "", False, False), "game")
        self.assertEqual(classify(r"D:\Game\YuanShen.exe", "", False, False), "game")
        self.assertEqual(classify("", "原神", False, False), "game")
        self.assertEqual(classify("msedge.exe", "原神 - 搜索", False, False), "desktop")


class WindowsMediaTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_full_duration_and_title_from_the_foreground_media_session(self):
        session = Mock(source_app_user_model_id="Chrome")
        session.get_playback_info.return_value = SimpleNamespace(playback_status=PlaybackStatus.PLAYING)
        session.get_timeline_properties.return_value = SimpleNamespace(
            start_time=timedelta(seconds=45),
            end_time=timedelta(seconds=1260),
            position=timedelta(seconds=50),
        )
        session.try_get_media_properties_async = AsyncMock(return_value=SimpleNamespace(
            title="山河故事", subtitle="第12集", album_title="",
        ))
        activity = WindowsActivity()
        activity.media_manager = Mock()
        activity.media_manager.get_current_session.return_value = session

        background = await activity._media_playback("msedge.exe", fullscreen=True)
        windowed = await activity._media_playback("chrome.exe", fullscreen=False)
        self.assertFalse(background.playing)
        self.assertTrue(windowed.playing)
        session.get_timeline_properties.assert_not_called()
        session.try_get_media_properties_async.assert_not_awaited()

        playback = await activity._media_playback("chrome.exe", fullscreen=True)
        self.assertEqual((playback.playing, playback.title, playback.duration_seconds), (True, "山河故事 第12集", 1215))

    def test_maximized_window_with_title_bar_is_not_fullscreen(self):
        bounds = (0, 0, 1920, 1080)
        with (
            patch("desk_light.activity.win32api.MonitorFromWindow"),
            patch("desk_light.activity.win32api.GetMonitorInfo", return_value={"Monitor": bounds}),
            patch("desk_light.activity.win32gui.GetWindowRect", return_value=bounds),
            patch("desk_light.activity.win32gui.GetWindowLong", return_value=win32con.WS_CAPTION) as style,
        ):
            self.assertFalse(window_is_fullscreen(1))
            style.return_value = win32con.WS_POPUP
            self.assertTrue(window_is_fullscreen(1))


class BrowserPlaybackTest(unittest.TestCase):
    def test_second_listener_cannot_share_the_playback_port(self):
        first, second = BrowserActivity(), BrowserActivity()
        with patch("desk_light.browser_playback.ADDRESS", ("127.0.0.1", 0)):
            first.start()
        self.addCleanup(first.close)
        self.assertIsNotNone(first.server)
        port = first.server.server_port
        with patch("desk_light.browser_playback.ADDRESS", ("127.0.0.1", port)):
            second.start()
            self.addCleanup(second.close)
            self.assertIsNone(second.server)
            first.close()
            second.start()
            self.assertIsNotNone(second.server)

    def test_edge_matches_its_active_tab_title_with_a_multiple_tab_suffix(self):
        observer = BrowserActivity()
        observer.set_enabled(True)
        title = f"{UPLOADED_SERIES}_哔哩哔哩_bilibili"
        self.assertTrue(observer.receive({"browser": "msedge.exe", "title": title, "mediaTitle": "", "duration": 6752}))
        for suffix in (" 和另外 6 个页面 - 个人 - Microsoft\u200b Edge",
                       " and 1 more page - Personal - Microsoft Edge"):
            with self.subTest(suffix=suffix):
                self.assertEqual(observer.active("msedge.exe", title + suffix).duration_seconds, 6752)
        self.assertIsNone(observer.active("msedge.exe", "其他页面 和另外 6 个页面 - 个人 - Microsoft Edge"))
        self.assertIsNone(observer.active("msedge.exe", title + " 和另外 6 个页面分析 - Microsoft Edge"))

    def test_playback_context_is_bound_to_the_matching_title(self):
        observer = BrowserActivity()
        observer.set_enabled(True)
        data = {"browser": "msedge.exe", "title": "薄明色夜 05", "mediaTitle": "",
                "duration": 1440, "context": "简介：少女进入了废墟。标签：动画。分集：第五话。"}
        self.assertTrue(observer.receive(data))
        self.assertEqual(observer.active("msedge.exe", data["title"]).context, data["context"])
        self.assertIsNone(observer.active("msedge.exe", "另一个标签页"))
        self.assertFalse(observer.receive({**data, "context": "长" * 601}))

    def test_only_fresh_signals_for_the_foreground_browser_and_title_count(self):
        observer = BrowserActivity()
        observer.set_enabled(True)
        data = {"browser": "msedge.exe", "title": "电影完整版", "mediaTitle": "", "duration": 1260}
        with patch("desk_light.browser_playback.time.monotonic", return_value=10) as clock:
            self.assertTrue(observer.receive(data))
            self.assertIsNone(observer.active("chrome.exe", "电影完整版 - Google Chrome"))
            self.assertIsNone(observer.active("msedge.exe", "其它页面 - Microsoft Edge"))
            self.assertEqual(observer.active("msedge.exe", "电影完整版 - Microsoft Edge").duration_seconds, 1260)
            clock.return_value = 13.1
            self.assertIsNone(observer.active("msedge.exe", "电影完整版 - Microsoft Edge"))
            self.assertFalse(observer.receive({**data, "duration": float("nan")}))
            self.assertTrue(observer.receive({**data, "duration": 0}))
            self.assertIsNone(observer.active("msedge.exe", "电影完整版 - Microsoft Edge"))

    def test_regular_website_cannot_report_a_playback_session(self):
        observer = BrowserActivity()
        with patch("desk_light.browser_playback.ADDRESS", ("127.0.0.1", 0)):
            observer.start()
            self.addCleanup(observer.close)
            conn = HTTPConnection("127.0.0.1", observer.server.server_port, timeout=2)
            self.addCleanup(conn.close)
            payload = json.dumps({"browser": "msedge.exe", "title": "电影完整版",
                                  "mediaTitle": "", "duration": 1260})
            for origin, expected in (("https://example.com", 403), (EXTENSION_ORIGIN, 400)):
                conn.request("POST", URL_PATH, payload if origin == EXTENSION_ORIGIN else None,
                             {"Origin": origin, "Content-Type": "application/json"})
                response = conn.getresponse()
                self.assertEqual(response.status, expected)
                response.read()
            observer.set_enabled(True)
            conn.request("POST", URL_PATH, payload, {"Origin": EXTENSION_ORIGIN, "Content-Type": "application/json"})
            response = conn.getresponse()
            self.assertEqual(response.status, 204)
            response.read()
            self.assertIsNotNone(observer.active("msedge.exe", "电影完整版 - Microsoft Edge"))

    def test_switching_off_clears_playback_and_wakes_waiting_browser(self):
        observer = BrowserActivity()
        observer.set_enabled(True)
        data = {"browser": "msedge.exe", "title": "电影完整版", "mediaTitle": "", "duration": 1260}
        self.assertTrue(observer.receive(data))
        with patch("desk_light.browser_playback.ADDRESS", ("127.0.0.1", 0)):
            observer.start()
            self.addCleanup(observer.close)

            def status(path):
                conn = HTTPConnection("127.0.0.1", observer.server.server_port, timeout=4)
                try:
                    conn.request("POST", path, headers={"Origin": EXTENSION_ORIGIN})
                    return conn.getresponse().status
                finally:
                    conn.close()

            self.assertEqual(status(STATUS_PATH), 204)
            started = threading.Event()
            wait_for_change = observer.disabled.wait

            def track_wait(seconds):
                if seconds:
                    started.set()
                return wait_for_change(seconds)

            with patch.object(observer.disabled, "wait", side_effect=track_wait), ThreadPoolExecutor() as pool:
                waiting = pool.submit(status, WATCH_PATH)
                self.assertTrue(started.wait(2))
                observer.set_enabled(False)
                self.assertEqual(waiting.result(timeout=3), 409)
            self.assertFalse(observer.receive(data))
            self.assertIsNone(observer.active("msedge.exe", "电影完整版"))
            self.assertEqual(status(STATUS_PATH), 409)
            observer.set_enabled(True)
            self.assertEqual(status(STATUS_PATH), 204)


class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.lamp, self.desktop = Lamp(), Desktop()
        config = Config(automatic=True)
        self.control = Coordinator(config, lambda *_: None, lamp=self.lamp, activity=self.desktop)
        self.control.weather = Weather("测试", 61, 95, True)
        await self.control.refresh()
        fixed_time = patch("desk_light.runtime.datetime")
        self.clock = fixed_time.start()
        self.clock.now.return_value = datetime(2026, 1, 1, 14, 0)
        self.addCleanup(fixed_time.stop)

    async def test_browser_detection_requires_automation_and_activity_rules(self):
        initial = self.control.config
        for automatic, activity_enabled in ((True, True), (False, True), (True, False), (True, True)):
            await self.control.configure(replace(initial, automatic=automatic, activity_enabled=activity_enabled))
            self.assertEqual(self.desktop.browser_enabled, automatic and activity_enabled)

    async def test_stop_cancels_in_flight_commands_before_closing_the_lamp(self):
        started = asyncio.Event()
        finished = asyncio.Event()

        async def stuck_apply(_values):
            started.set()
            try:
                await asyncio.Future()
            finally:
                finished.set()

        async def close():
            self.assertTrue(finished.is_set())

        self.lamp.close = AsyncMock(side_effect=close)
        self.desktop.close = Mock()
        with patch.object(self.lamp, "apply", side_effect=stuck_apply):
            command = asyncio.create_task(self.control.command("亮度调到60"))
            try:
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.wait_for(self.control.stop(), 1)
                self.assertTrue(command.cancelled())
            finally:
                command.cancel()
                await asyncio.gather(command, return_exceptions=True)
        self.lamp.close.assert_awaited_once()
        self.desktop.close.assert_called_once()

    async def test_cancel_timer_clears_countdown_and_leaves_the_lamp_on(self):
        await self.control.configure(replace(self.control.config, automatic=False))
        events = []
        self.control.emit = lambda *event: events.append(event)
        with patch("desk_light.runtime.run_blocking", side_effect=AssertionError("Local command used a worker")):
            await self.control.command("20分钟后关灯")
            deadline = self.control.shutdown_at
            with patch("desk_light.runtime.time.time", return_value=deadline - 20 * 60):
                await self.control.tick()
            self.assertIn(("timer", "20:00 后关灯"), events)
            await self.control.command("关闭定时")
        self.assertIsNone(self.control.shutdown_at)
        self.assertIn(("timer", "无关灯定时"), events)
        with patch("desk_light.runtime.time.time", return_value=deadline + 1):
            await self.control.tick()
        self.assertEqual(self.lamp.writes, [])
        self.assertEqual(self.lamp.values["power"], 1)

    async def test_ten_second_shutdown_does_not_fire_early(self):
        await self.control.configure(replace(self.control.config, automatic=False))
        events = []
        self.control.emit = lambda *event: events.append(event)
        with patch("desk_light.runtime.time.time", return_value=1000):
            await self.control.command("10秒钟后关灯")
        self.assertEqual(self.control.shutdown_at, 1010)
        self.assertIn(("timer", "00:10 后关灯"), events)
        with patch("desk_light.runtime.time.time", return_value=1009.9):
            await self.control.tick()
        self.assertEqual(self.lamp.writes, [])
        with patch("desk_light.runtime.time.time", return_value=1010):
            await self.control.tick()
        self.assertEqual(self.lamp.writes, [{"power": 0}])
        self.assertIsNone(self.control.shutdown_at)
        self.assertEqual(self.lamp.values["power"], 0)

    async def test_clock_shutdown_displays_the_requested_time(self):
        await self.control.configure(replace(self.control.config, automatic=False))
        events = []
        self.control.emit = lambda *event: events.append(event)
        now = datetime(2026, 1, 1, 14, 0)
        with patch("desk_light.runtime.time.time", return_value=now.timestamp()):
            await self.control.command("五点18分关灯")
        self.assertEqual(self.control.shutdown_at, datetime(2026, 1, 1, 17, 18).timestamp())
        self.assertTrue(any(kind == "timer" and "17:18" in text for kind, text in events))

    async def test_day_and_dark_commands_apply_manual_presets_and_keep_the_schedule(self):
        original_config = self.control.config
        for spoken, scene in (("切换到白天。", "day"), ("切换到黑夜。", "night")):
            with self.subTest(spoken=spoken):
                command = await self.control.command(spoken)
                self.assertEqual(command.scene, scene)
                self.assertEqual(self.lamp.values, scene_values(scene))
                await self.control.tick()
                self.assertEqual(self.lamp.values, scene_values(scene))
        await self.control.resume_automatic()
        self.assertEqual(self.lamp.values["brightness"], 78)
        self.assertEqual(self.control.config, original_config)

    async def test_rules_mode_never_calls_model_and_restores_after_lock(self):
        with patch("desk_light.runtime.predict_activity") as model:
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 78)
            await self.control.manual({"brightness": 41}, "manual")
            self.desktop.sample = replace(self.desktop.sample, locked=True)
            await self.control.tick()
            self.assertEqual(self.lamp.values["power"], 0)
            self.desktop.sample = replace(self.desktop.sample, locked=False)
            await self.control.tick()
            self.assertEqual(self.lamp.values, {"power": 1, "brightness": 41, "temperature": 4650})
            model.assert_not_called()

    async def test_qwen_mode_runs_once_then_reuses_cached_decision(self):
        await self.control.configure(replace(self.control.config, activity_mode="qwen"))
        with patch("desk_light.runtime.predict_activity", return_value="reading") as model:
            await self.control.tick()
            await asyncio.wait_for(self.control.model_job, 2)
            await self.control.tick()
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 30)
            self.assertEqual(model.call_count, 1)

    async def test_qwen_cannot_override_film_gate_even_if_cached(self):
        await self.control.configure(replace(self.control.config, activity_mode="qwen"))
        self.desktop.sample = Activity(kind="desktop")
        self.desktop.signals = AppSignals("chrome.exe", "电影完整版", True, True, "desktop", duration_seconds=1200)
        with patch("desk_light.runtime.predict_activity", return_value="film"), patch(
            "desk_light.runtime.predict_media"
        ) as media_model:
            await self.control.tick()
            await asyncio.wait_for(self.control.model_job, 2)
            await self.control.tick()
            media_model.assert_not_called()
        self.assertEqual(self.control.stable_kind, "desktop")
        self.assertEqual(self.lamp.values["brightness"], 64)

    async def test_media_model_resolves_unlabelled_content_and_stops_on_fullscreen_exit(self):
        await self.control.configure(replace(self.control.config, activity_mode="qwen"))
        self.desktop.sample = Activity(kind="desktop")
        self.desktop.signals = AppSignals("msedge.exe", "薄明色夜 05", True, True, "desktop", duration_seconds=1440,
                                          media_context="类型：剧情动画。分集：第五话。")
        with patch("desk_light.runtime.predict_media", return_value="film") as model:
            await self.control.tick()
            await asyncio.wait_for(self.control.model_job, 2)
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 15)
            model.assert_called_once_with(self.control.config.activity_model, self.desktop.signals)
            self.desktop.signals = replace(self.desktop.signals, fullscreen=False)
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 64)

    async def test_tag_prediction_does_not_override_media_model(self):
        await self.control.configure(replace(self.control.config, activity_mode="qwen"))
        self.desktop.sample = Activity(kind="film")
        self.desktop.signals = AppSignals("msedge.exe", "电影完整版", True, True, "film", duration_seconds=5400,
                                          media_context="简介：UP 主讲解电影剧情。")
        with patch("desk_light.runtime.predict_media", return_value="desktop"):
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 64)
            await asyncio.wait_for(self.control.model_job, 2)
            await self.control.tick()
            self.assertEqual(self.lamp.values["brightness"], 64)

    async def test_exiting_fullscreen_ends_film_without_waiting_for_debounce(self):
        title = f"{UPLOADED_SERIES}_哔哩哔哩_bilibili - Microsoft Edge"
        kind = classify("msedge.exe", title, True, True, duration_seconds=6752)
        self.desktop.sample = Activity(kind=kind)
        self.desktop.signals = AppSignals("msedge.exe", title, True, True, kind, duration_seconds=6752)
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 15)

        self.desktop.sample = Activity(kind="desktop")
        self.desktop.signals = replace(self.desktop.signals, fullscreen=False, rule="desktop")
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 64)

    async def test_resume_applies_the_current_scene_and_allows_the_next_automatic_change(self):
        await self.control.tick()
        await self.control.manual({"brightness": 41}, "manual")
        self.desktop.sample = Activity(kind="game")
        self.desktop.signals = AppSignals("YuanShen.exe", "原神", False, True, "game")
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 41)

        await self.control.resume_automatic()

        self.assertEqual(self.lamp.values["brightness"], 32)
        self.assertTrue(self.control.config.automatic)
        self.assertEqual(self.control.manual_until, 0)
        self.desktop.sample = Activity(kind="game", locked=True)
        await self.control.tick()
        self.assertEqual(self.lamp.values["power"], 0)
        self.desktop.sample = Activity(kind="game")
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 32)
        self.assertEqual(self.lamp.values["power"], 1)

    async def test_resume_does_not_enable_automatic_when_disabled(self):
        await self.control.configure(replace(self.control.config, automatic=False))
        await self.control.manual({"brightness": 41}, "manual")
        await self.control.resume_automatic()
        self.assertFalse(self.control.config.automatic)
        self.assertEqual(self.lamp.values["brightness"], 41)

    async def test_in_progress_manual_write_does_not_reinstate_the_hold(self):
        started, finish = asyncio.Event(), asyncio.Event()
        apply = self.lamp.apply

        async def slow_manual(values):
            if values == {"brightness": 41}:
                started.set()
                await finish.wait()
            return await apply(values)

        with patch.object(self.lamp, "apply", side_effect=slow_manual):
            manual = asyncio.create_task(self.control.manual({"brightness": 41}, "manual"))
            await asyncio.wait_for(started.wait(), 2)
            resume = asyncio.create_task(self.control.resume_automatic())
            await asyncio.sleep(0)
            finish.set()
            await asyncio.wait_for(asyncio.gather(manual, resume), 2)
        self.assertEqual(self.control.manual_until, 0)
        self.assertIsNone(self.control.manual_snapshot)
        self.assertEqual(self.lamp.values["brightness"], 78)

    async def test_dawn_brightness_is_applied_and_removed_without_a_scene_change(self):
        self.desktop.sample = Activity(kind="game")
        self.desktop.signals = AppSignals("YuanShen.exe", "原神", False, True, "game")
        self.clock.now.return_value = datetime(2026, 1, 1, 5, 59)
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 1)

        self.clock.now.return_value = datetime(2026, 1, 1, 6, 0)
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 32)

    async def test_explicit_restart_preserves_manual_brightness_until_resumed(self):
        self.clock.now.return_value = datetime(2026, 1, 1, 4, 30)

        with patch.object(self.control, "_watch"):
            await self.control.start(preserve_manual=True)
            await self.control.task
        await self.control.tick()
        self.assertEqual(self.lamp.values["brightness"], 33)
        self.assertEqual(self.control.manual_snapshot, self.lamp.values)

        await self.control.resume_automatic()
        self.assertEqual(self.lamp.values["brightness"], 1)

    async def test_saved_preset_and_reset_take_effect_without_switching_scenes(self):
        await self.control.tick()
        self.assertEqual(self.lamp.values, {"power": 1, "brightness": 78, "temperature": 4650})
        config = self.control.config
        await self.control.configure(replace(config, auto_presets={"work": {"brightness": 34, "temperature": 4150}}))
        await self.control.tick()
        self.assertEqual(self.lamp.values, {"power": 1, "brightness": 46, "temperature": 4150})

        await self.control.configure(config)
        await self.control.tick()
        self.assertEqual(self.lamp.values, {"power": 1, "brightness": 78, "temperature": 4650})
