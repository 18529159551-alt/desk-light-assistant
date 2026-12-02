from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Config:
    automatic: bool = False
    morning: str = "07:00"
    evening: str = "21:30"
    activity_enabled: bool = True
    away_enabled: bool = True
    idle_minutes: int = 15
    weather_enabled: bool = True
    city: str = ""
    model: str = "qwen3.5:9b"
    activity_model: str = "qwen3.5:0.8b"
    activity_mode: str = "rules"
    games: str = ""
    auto_presets: dict[str, dict[str, int | None]] = field(default_factory=dict)
    voice_shortcut: str = "Ctrl+Alt+Shift+L"


@dataclass(frozen=True)
class Activity:
    kind: str = "desktop"
    locked: bool = False
    display_off: bool = False
    idle_seconds: int = 0


@dataclass(frozen=True)
class Weather:
    city: str
    code: int
    cloud: int
    daylight: bool

    @property
    def dark(self):
        return self.daylight and (self.cloud >= 75 or self.code >= 45)

    @property
    def description(self):
        condition = ("雷暴" if self.code >= 95 else "降雪" if 71 <= self.code <= 77 else
                     "降雨" if self.code >= 51 else "有雾" if self.code >= 45 else
                     "阴天" if self.cloud >= 75 else "晴或多云")
        return f"{self.city} · {condition} · 云量 {self.cloud}%"


@dataclass(frozen=True)
class Decision:
    scene: str
    values: dict[str, int]
    reason: str


SCENES = {
    "day": ("白天默认", 52, 4200),
    "night": ("夜间默认", 24, 3000),
    "work": ("专注", 66, 4650),
    "game": ("游戏", 32, 3750),
    "film": ("观影", 15, 2900),
    "break": ("休息", 30, 3150),
    "away": ("关灯", 0, 2700),
}
AUTO_PRESET_DEFAULTS = {key: preset for key, preset in SCENES.items() if key != "away"}
AUTO_PRESET_DEFAULTS.update({
    "night_limit": ("夜间上限", 40, 3800),
    "dawn": ("凌晨", 1, None),
})
PRESET_LIMITS = {"brightness": (1, 100), "temperature": (2700, 6500)}
DAWN_END_MINUTES = 6 * 60


def minutes_at(value):
    if len(value) != 5 or value[2] != ":" or not (value[:2].isdigit() and value[3:].isdigit()):
        raise ValueError("时间请用 07:00 这样的 24 小时格式。")
    hour, minute = map(int, value.split(":"))
    if not 0 <= hour < 24 or not 0 <= minute < 60:
        raise ValueError("请输入有效的小时和分钟。")
    return 60 * hour + minute


def validate_auto_presets(presets):
    if not isinstance(presets, dict):
        raise ValueError("自动场景个性化设置无效。")
    for key, values in presets.items():
        if key not in AUTO_PRESET_DEFAULTS or not isinstance(values, dict) or values.keys() - PRESET_LIMITS.keys():
            raise ValueError("自动场景个性化包含未知项目。")
        for prop, value in values.items():
            if key == "dawn" and prop == "temperature" and value is None:
                continue
            low, high = PRESET_LIMITS[prop]
            if type(value) is not int or not low <= value <= high:
                raise ValueError("亮度需在 1–100% 之间，色温需在 2700–6500 K 之间。")


def automatic_preset(key, overrides):
    _, brightness, temperature = AUTO_PRESET_DEFAULTS[key]
    selected = overrides.get(key, {})
    return selected.get("brightness", brightness), selected.get("temperature", temperature)


def validate_config(config):
    if minutes_at(config.morning) == minutes_at(config.evening):
        raise ValueError("白天和夜间切换时间需要不同。")
    if type(config.idle_minutes) is not int or not 1 <= config.idle_minutes <= 120:
        raise ValueError("空闲关灯设为 1–120 分钟。")
    if max(len(config.model), len(config.activity_model)) > 180 or len(config.city) > 80 or len(config.games) > 500:
        raise ValueError("城市、模型或游戏应用名单过长。")
    if config.activity_mode not in {"rules", "qwen"}:
        raise ValueError("活动识别方式无效。")
    validate_auto_presets(config.auto_presets)
    return config


def scene_values(scene):
    _, brightness, temperature = SCENES[scene]
    return ({"power": 1, "brightness": brightness, "temperature": temperature}
            if brightness else {"power": 0})


def compute_scene(config: Config, now: datetime, activity: Activity, weather: Weather | None = None) -> Decision:
    minute = now.hour * 60 + now.minute
    day, night = minutes_at(config.morning), minutes_at(config.evening)
    daytime = day <= minute < night if day < night else minute >= day or minute < night
    kind = activity.kind if config.activity_enabled else "desktop"
    media = activity.kind in {"game", "film", "call"}
    if config.away_enabled and (activity.locked or activity.display_off):
        return Decision("away", scene_values("away"), "锁屏或显示器已关闭")
    if config.away_enabled and activity.idle_seconds >= config.idle_minutes * 60 and not media:
        return Decision("away", scene_values("away"), "电脑已空闲")
    scene = {"game": "game", "film": "film", "work": "work", "call": "work", "reading": "break"}.get(
        kind, "day" if daytime else "night")
    reason = "前台应用与播放状态" if scene not in {"day", "night"} else "本机时间"
    brightness, temperature = automatic_preset(scene, config.auto_presets)
    if not daytime and scene in {"work", "game", "break"}:
        max_brightness, max_temperature = automatic_preset("night_limit", config.auto_presets)
        brightness = min(brightness, max_brightness)
        temperature = min(temperature, max_temperature)
    if not daytime and minute < min(day, DAWN_END_MINUTES):
        brightness, dawn_temperature = automatic_preset("dawn", config.auto_presets)
        if dawn_temperature is not None:
            temperature = dawn_temperature
        reason += " · 凌晨最低亮度" if brightness == 1 else " · 凌晨个性化亮度"
    if daytime and config.weather_enabled and weather and weather.dark and scene in {"day", "work"}:
        brightness = min(brightness + 12, PRESET_LIMITS["brightness"][1])
        reason += " · 阴雨补光"
    return Decision(scene, {"power": 1, "brightness": brightness, "temperature": temperature}, reason)
