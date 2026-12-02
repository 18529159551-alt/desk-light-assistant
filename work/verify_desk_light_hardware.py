"""Verify scenes, simulated desktop events, local speech and the timer on the real light.

The lamp is returned to its initial state. Close any running desktop lamp panel first.
"""

import asyncio
import sys
import time
import wave
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.coinit_flags = 0  # This console process has no GUI message loop; WinRT BLE needs MTA.

import numpy as np

from desk_light.activity import AppSignals
from desk_light.rules import Activity, Config, Weather
from desk_light.runtime import Coordinator
from desk_light.session import LightSession
from desk_light.voice import VoiceInput


class DesktopFixture:
    def set_browser_enabled(self, enabled):
        pass

    signals = AppSignals("code.exe", "Python", False, False, "work")
    sample = Activity(kind="work")

    async def read(self, _games):
        return self.sample


def spoken_command():
    audio = Path(__file__).with_name("desk-light-voice") / "command-test.wav"
    with wave.open(str(audio)) as wav:
        assert wav.getsampwidth() == 2
        rate, channels = wav.getframerate(), wav.getnchannels()
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    return VoiceInput().transcribe(samples.reshape(-1, channels).astype(np.float32) / 32768, rate)


async def main():
    desktop = DesktopFixture()
    lamp = LightSession()
    control = Coordinator(Config(automatic=True), lambda *_: None, lamp=lamp, activity=desktop)
    try:
        baseline = await control.refresh()
        assert baseline, "could not connect"
        print("Connected to real lamp", flush=True)
        try:
            with patch("desk_light.runtime.datetime") as clock:
                clock.now.return_value = datetime(2026, 1, 1, 14)
                control.weather = Weather("测试城市", 61, 95, True)
                await control.tick()
                assert (await lamp.refresh())["brightness"] == 78
                print("Daytime + rain + working scene confirmed by the lamp", flush=True)

                desktop.signals = AppSignals("game.exe", "Game", False, True, "game")
                desktop.sample = Activity(kind="game")
                await control.tick()
                control.candidate_since -= 5
                await control.tick()
                assert (await lamp.refresh())["brightness"] == 32
                desktop.signals = AppSignals("chrome.exe", "哔哩哔哩", True, True, "film",
                                             media_title="电影完整版", duration_seconds=5400)
                desktop.sample = Activity(kind="film")
                await control.tick()
                control.candidate_since -= 5
                await control.tick()
                assert (await lamp.refresh())["brightness"] == 15
                print("Game and video activity select distinct scenes on the real lamp", flush=True)

                desktop.signals = AppSignals("myreader.exe", "正在阅读电子书", False, False, "desktop")
                desktop.sample = Activity()
                await control.configure(replace(control.config, activity_mode="qwen"))
                await control.tick()
                control.candidate_since -= 5
                await control.tick()
                assert control.model_job is not None
                await asyncio.wait_for(control.model_job, 30)
                await control.tick()
                assert (await lamp.refresh())["brightness"] == 30, control.model_results
                print("Optional small Qwen classifies an unfamiliar reader and applies its scene", flush=True)

                await control.configure(replace(control.config, activity_mode="rules"))
                desktop.signals = AppSignals("code.exe", "Python", False, False, "work")
                desktop.sample = Activity(kind="work")
                await control.tick()
                control.candidate_since -= 5
                await control.tick()

                desktop.sample = Activity(kind="work", locked=True)
                await control.tick()
                assert (await lamp.refresh())["power"] == 0
                desktop.sample = Activity(kind="work")
                await control.tick()
                assert (await lamp.refresh())["power"] == 1
                print("Lock and resume scenes confirmed by the lamp", flush=True)

                clock.now.return_value = datetime(2026, 1, 1, 23)
                await control.tick()
                assert (await lamp.refresh())["brightness"] == 40
                print("Night-time adjustment confirmed by the lamp", flush=True)

                command = await control.command("把桌面调到适合看电影，想要像影院的灯光")
                actual = await lamp.refresh()
                if command and command.action == "scene":
                    assert command.scene == "film" and actual["brightness"] == 15
                else:
                    assert command and command.action == "set" and 1 <= command.values.get("brightness", 0) <= 30
                    assert all(actual[name] == value for name, value in command.values.items())
                print("Complex Chinese text -> local Qwen 9B -> cinema lighting confirmed", flush=True)

                text = await asyncio.to_thread(spoken_command)
                assert "40%" in text
                await control.manual({"brightness": 37}, "voice test setup")
                await control.command(text)
                assert (await lamp.refresh())["brightness"] == 40
                print("Mandarin WAV -> recognized command -> lamp writes and verifies 40%", flush=True)

                await control.command("1分钟后关灯")
                assert control.shutdown_at is not None
                control.shutdown_at = time.time() - 5
                await control.tick()
                assert control.shutdown_at is None and (await lamp.refresh())["power"] == 0
                print("Scheduled power-off confirmed by the lamp", flush=True)
        finally:
            await lamp.apply(baseline)
            assert await lamp.refresh() == baseline
            print("Original lamp state restored", flush=True)
    finally:
        await lamp.close()


if __name__ == "__main__":
    asyncio.run(main())
