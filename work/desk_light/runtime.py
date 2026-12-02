import asyncio
import math
import threading
import time
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime

import pythoncom

from .activity import WindowsActivity
from .commands import MAX_COMMAND_LENGTH, interpret, parse_simple, predict_activity, predict_media
from .diagnostics import record
from .rules import SCENES, compute_scene, scene_values
from .session import LightSession
from .weather import WeatherClient

ACTIVITY_LABELS = {"desktop": "桌面", "work": "学习工作", "game": "游戏", "film": "观影",
                   "reading": "阅读", "call": "会议", "away": "离席"}
NO_SHUTDOWN_TIMER_TEXT = "无关灯定时"


async def run_blocking(function, /, *args, **kwargs):
    """Run an I/O or inference call without making it a condition of process exit."""
    result = Future()

    def run():
        if not result.set_running_or_notify_cancel():
            return
        try:
            value = function(*args, **kwargs)
        except BaseException as error:
            result.set_exception(error)
        else:
            result.set_result(value)

    threading.Thread(target=run, name="desk-light-blocking", daemon=True).start()
    return await asyncio.wrap_future(result)


class Coordinator:
    def __init__(self, config, emit, *, lamp=None, activity=None):
        self.config, self.emit = config, emit
        self.lamp = lamp or LightSession()
        self.activity = activity or WindowsActivity()
        self.weather_client = WeatherClient()
        self.weather = None
        self.weather_due = 0
        self.weather_job = None
        self.model_job = None
        self.model_due = 0
        self.model_signature = None
        self.model_results = {}
        self.model_note = ""
        self.activity_candidate = None
        self.candidate_since = 0.0
        self.stable_signature = None
        self.stable_kind = "desktop"
        self.manual_until = 0.0
        self.manual_snapshot = None
        self.was_away = False
        self.last_rule = None
        self.failed_until = 0.0
        self.shutdown_at = None
        self.shutdown_clock = None
        self.last_lamp_check = 0.0
        self.state = {}
        self.lamp_busy = False
        self.bluetooth_status = None
        self.operation_lock = asyncio.Lock()
        self.tick_lock = asyncio.Lock()
        self.task = None
        self.requests = set()
        self.stopping = False
        self.generation = 0

    async def start(self, *, preserve_manual=False):
        self.activity.set_browser_enabled(self.config.automatic and self.config.activity_enabled)
        self.activity.start()
        if preserve_manual:
            self.manual_until = hold_until = time.monotonic() + 45 * 60
        self.task = asyncio.create_task(self._watch())
        state = await self.refresh()
        if preserve_manual and state and self.manual_until == hold_until:
            self.manual_snapshot = dict(state)

    async def stop(self):
        self.stopping = True
        self.activity.set_browser_enabled(False)
        current = asyncio.current_task()
        pending = {task for task in (self.task, self.weather_job, self.model_job, *self.requests)
                   if task is not None and task is not current and not task.done()}
        for task in pending:
            task.cancel()
        try:
            await asyncio.gather(*pending, return_exceptions=True)
            await self.lamp.close()
        finally:
            self.activity.close()

    async def configure(self, config):
        if self.stopping:
            return
        enabling = config.automatic and not self.config.automatic
        weather_changed = config.city != self.config.city or config.weather_enabled != self.config.weather_enabled
        mode_changed = (config.activity_mode != self.config.activity_mode
                        or config.activity_model != self.config.activity_model)
        self.config = config
        self.activity.set_browser_enabled(config.automatic and config.activity_enabled)
        self.last_rule = None
        if weather_changed:
            self.weather = None
            self.weather_due = 0
        if mode_changed:
            self.generation += 1
            self.model_results.clear()
            self.model_due = 0
            self.model_signature = None
            self.model_note = ""
        if enabling:
            self.manual_until = 0

    async def _operate(self, values=None, show_activity=True):
        if self.lamp_busy and not show_activity:
            return None
        async with self.operation_lock:
            return await self._operate_locked(values, show_activity)

    async def _operate_locked(self, values, show_activity):
        self.lamp_busy = True
        if show_activity:
            self.emit("connection", "正在与灯带同步…")
        try:
            self.state = (await self.lamp.refresh() if values is None else await self.lamp.apply(values))
            self.emit("state", self.state)
            self.emit("connection", "蓝牙已连接 · 数据已确认")
            self._record_bluetooth()
            self.last_lamp_check = time.monotonic()
            return self.state
        except Exception as error:
            self.last_lamp_check = time.monotonic()
            self.emit("connection", "蓝牙未同步 · 将重试")
            self._record_bluetooth(error)
            message = str(error).strip()
            if show_activity:
                self.emit("notice", message if any('\u4e00' <= c <= '\u9fff' for c in message) else
                          "暂时读不到灯带，请确认灯带供电及蓝牙连接。")
            return None
        finally:
            self.lamp_busy = False

    def _record_bluetooth(self, error=None):
        status = type(error) if error is not None else "ready"
        if status != self.bluetooth_status:
            self.bluetooth_status = status
            record("bluetooth_failed" if error is not None else "bluetooth_ready", error)

    def _track_request(self):
        if self.stopping:
            raise asyncio.CancelledError
        task = asyncio.current_task()
        if task not in self.requests:
            self.requests.add(task)
            task.add_done_callback(self.requests.discard)

    async def refresh(self):
        self._track_request()
        return await self._operate()

    async def manual(self, values, label):
        self._track_request()
        # Establish the override before the write so the next automatic tick cannot undo it.
        previous = self.manual_until
        hold_until = time.monotonic() + 45 * 60
        self.manual_until = hold_until
        state = await self._operate(values)
        if self.manual_until != hold_until:
            return
        if state is None:
            self.manual_until = previous
            return
        self.manual_snapshot = dict(state)
        self.last_rule = None
        self.emit("notice", f"已应用 · {label}")

    async def command(self, text):
        self._track_request()
        self.emit("command_busy", True)
        try:
            state = dict(self.state)
            cmd = parse_simple(text, state) if 1 <= len(text.strip()) <= MAX_COMMAND_LENGTH else None
            if cmd is None:
                cmd, source = await run_blocking(interpret, text, self.config.model, state, force_model=True)
            else:
                source = "快捷指令"
            if cmd.action == "set":
                await self.manual(cmd.values, source)
            elif cmd.action == "scene":
                await self.manual(scene_values(cmd.scene), f"{source} · {SCENES[cmd.scene][0]}")
            elif cmd.action == "status":
                await self.refresh()
            elif cmd.action == "timer":
                self._schedule_shutdown(cmd.timer)
            elif cmd.action == "cancel_timer":
                self._clear_shutdown()
                self.emit("notice", "关灯定时已取消")
            return cmd
        except (ValueError, RuntimeError) as error:
            record("command_failed", error)
            self.emit("notice", str(error))
        finally:
            self.emit("command_busy", False)

    def _schedule_shutdown(self, timer):
        now = time.time()
        if timer.clock_times:
            when = timer.next_clock_time(datetime.now())
            self.shutdown_at = when.timestamp()
            self.shutdown_clock = when.strftime("%m月%d日 %H:%M")
            notice = f"已设置 {self.shutdown_clock} 关灯"
        else:
            seconds = timer.delay_seconds
            self.shutdown_at = now + seconds
            self.shutdown_clock = None
            delay = f"{seconds // 60} 分钟" if seconds % 60 == 0 else f"{seconds} 秒"
            notice = f"已设置 {delay}后关灯"
        self._show_shutdown_countdown(self.shutdown_at - now)
        self.emit("notice", notice)

    def _show_shutdown_countdown(self, remaining):
        minutes, seconds = divmod(max(0, math.ceil(remaining)), 60)
        countdown = f"{minutes:02d}:{seconds:02d}"
        if minutes >= 60:
            countdown = f"{minutes // 60:02d}:{minutes % 60:02d}:{seconds:02d}"
        label = (f"{self.shutdown_clock} 关灯 · 剩余 {countdown}" if self.shutdown_clock
                 else f"{countdown} 后关灯")
        self.emit("timer", label)

    def _clear_shutdown(self):
        self.shutdown_at = None
        self.shutdown_clock = None
        self.emit("timer", NO_SHUTDOWN_TIMER_TEXT)

    async def _update_weather(self, city):
        try:
            sample = await run_blocking(self.weather_client.update, city)
        except Exception as error:
            if self.config.city == city:
                record("weather_failed", error)
                self.weather = None
                self.emit("weather", "天气暂不可用 · 仍按时间和活动调节")
        else:
            if self.config.city == city and self.config.weather_enabled:
                self.weather = sample
                self.emit("weather", sample.description if sample else "尚未设置天气城市")

    async def _model_classification(self, signature, model, signals, generation, media):
        try:
            label = await run_blocking(predict_media if media else predict_activity, model, signals)
        except Exception as error:
            if generation == self.generation:
                record("media_model_failed" if media else "activity_model_failed", error)
                self.model_note = "影视模型暂不可用 · 等待识别" if media else "Qwen 暂不可用 · 使用规则"
                self.model_due = time.monotonic() + 60
        else:
            if generation == self.generation:
                self.model_note = ""
                if len(self.model_results) >= 96:
                    self.model_results.pop(next(iter(self.model_results)))
                self.model_results[signature] = label

    def _activity_kind(self, activity, now, *, immediate=False):
        signals = self.activity.signals
        qwen = self.config.activity_mode == "qwen" and self.config.activity_enabled
        media = qwen and signals.full_length_playback and activity.kind not in {"game", "call"}
        rule_kind = activity.kind
        if rule_kind == "film" and (qwen or not signals.full_length_playback):
            rule_kind = "desktop"
        title = signals.page_title or signals.title
        signature = (signals.executable, signals.media, signals.fullscreen, signals.rule,
                     title if media or signals.rule == "desktop" else "", signals.media_title,
                     signals.media_context if media else "", media)
        if signature != self.activity_candidate:
            self.activity_candidate, self.candidate_since = signature, now
        leaving_film = self.stable_kind == "film" and rule_kind != "film"
        if immediate or leaving_film or self.stable_signature is None or now - self.candidate_since >= 4:
            self.stable_signature = signature
            self.stable_kind = rule_kind
        if not qwen:
            return self.stable_kind, "本地规则"
        cached = self.model_results.get(self.stable_signature)
        if cached and (cached != "film" or media and signature == self.stable_signature):
            if self.stable_kind in {"game", "call"} and cached != self.stable_kind:
                return self.stable_kind, "本地 Qwen · 采用播放或应用信号"
            return cached, "本地 Qwen"
        due = now >= self.model_due or media and signature != self.model_signature
        if (self.config.automatic and not activity.locked and not activity.display_off and signals.executable
                and due and self.stable_signature == signature
                and (self.model_job is None or self.model_job.done())):
            self.model_due = now + 15
            self.model_signature = signature
            self.model_job = asyncio.create_task(
                self._model_classification(signature, self.config.activity_model, signals, self.generation, media))
        note = "本地 Qwen · 正在判断影视内容" if media else "本地规则 · 等待 Qwen"
        return self.stable_kind, self.model_note or note

    async def resume_automatic(self):
        self._track_request()
        async with self.tick_lock:
            if not self.config.automatic:
                return
            self.manual_until = 0
            self.manual_snapshot = None
            self.last_rule = None
            await self._tick(immediate=True)

    async def tick(self):
        async with self.tick_lock:
            await self._tick()

    async def _tick(self, *, immediate=False):
        now = time.monotonic()
        activity = await self.activity.read(self.config.games)
        kind, classifier = self._activity_kind(activity, now, immediate=immediate)
        self.emit("activity", f"{ACTIVITY_LABELS[kind]} · {classifier}")
        if self.config.weather_enabled and self.config.city:
            if now >= self.weather_due and (self.weather_job is None or self.weather_job.done()):
                self.weather_due = now + 20 * 60
                self.weather_job = asyncio.create_task(self._update_weather(self.config.city))
        else:
            self.emit("weather", "尚未设置天气城市" if self.config.weather_enabled else "天气补光关闭")

        if self.shutdown_at is not None:
            deadline = self.shutdown_at
            remaining = deadline - time.time()
            self._show_shutdown_countdown(remaining)
            if remaining <= 0 and not self.lamp_busy and now >= self.failed_until:
                if await self._operate({"power": 0}, False) is not None:
                    if self.shutdown_at == deadline:
                        self._clear_shutdown()
                    self.manual_until = now + 45 * 60
                    self.manual_snapshot = dict(self.state)
                    self.emit("notice", "定时关灯已执行")
                else:
                    self.failed_until = now + 30
        else:
            self.emit("timer", NO_SHUTDOWN_TIMER_TEXT)

        decision = compute_scene(self.config, datetime.now(), replace(activity, kind=kind), self.weather)
        manual = self.manual_until > now
        reason = ("自动控制已关闭" if not self.config.automatic else
                  "手动调节优先 · 自动场景暂缓" if manual and decision.scene != "away" else
                  f"{SCENES[decision.scene][0]}模式 · {decision.reason}")
        self.emit("rule", reason)
        ready = self.state and not self.lamp_busy and now >= self.failed_until
        if self.config.automatic and (immediate or ready):
            if decision.scene != "away" and manual:
                if self.was_away and self.manual_snapshot:
                    if await self._operate(self.manual_snapshot, False) is not None:
                        self.was_away = False
                    else:
                        self.failed_until = now + 30
            else:
                key = (decision.scene, tuple(decision.values.items()))
                if key != self.last_rule:
                    if await self._operate(decision.values, immediate) is not None:
                        self.last_rule, self.was_away = key, decision.scene == "away"
                        self.failed_until = 0
                        label = "已恢复自动" if immediate else "自动场景"
                        self.emit("notice", f"{label} · {SCENES[decision.scene][0]}")
                    else:
                        self.failed_until = now + 30
        if not self.lamp_busy and now - self.last_lamp_check >= 18:
            await self._operate(None, False)

    async def _watch(self):
        await asyncio.sleep(0.20)
        last_error = None
        while True:
            try:
                await self.tick()
            except Exception as error:
                if type(error) != last_error:
                    last_error = type(error)
                    record("automatic_scene_failed", error)
                self.emit("notice", f"自动场景暂时无法刷新 · {type(error).__name__}")
            else:
                last_error = None
            remaining = self.shutdown_at - time.time() if self.shutdown_at is not None else 2
            await asyncio.sleep(remaining if 0 < remaining < 2 else 2)


class BackgroundLoop:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="desk-light-controller", daemon=True)
        self.thread.start()

    def _run(self):
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        try:
            asyncio.set_event_loop(self.loop)
            self.loop.run_forever()
            pending = asyncio.all_tasks(self.loop)
            for task in pending:
                task.cancel()
            if pending:
                self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        finally:
            self.loop.close()
            pythoncom.CoUninitialize()

    def submit(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=1)
