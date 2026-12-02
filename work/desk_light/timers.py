import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta


NUMBER = r"(?:\d{1,6}|[零〇一二两三四五六七八九十百千]{1,10})"
PERIOD = r"凌晨|早上|上午|中午|下午|傍晚|晚上"
AMOUNT = rf"(?:{NUMBER}|半)"
UNIT = r"秒钟?|分钟?|个?小时"
MINUTE = rf"{AMOUNT}(?:分钟?)?"
PREFIX = r"(?:请|帮我|给我|设置|设定|定时|在|等|到|再过|过)*"
POWER_OFF = r"(?:自动)?(?:关灯|关闭(?:灯带|灯光|灯)|(?:把|让)(?:灯带|灯光|灯)(?:关闭|关掉|关))"
SUFFIX = r"(?:吧|好吗|可以吗)?"
DELAY = re.compile(
    rf"{PREFIX}(?P<amount>{AMOUNT})(?P<unit>{UNIT})(?:之后|以后|后)?{POWER_OFF}{SUFFIX}"
)
SPOKEN_CLOCK = re.compile(
    rf"{PREFIX}(?P<period>{PERIOD})?(?P<hour>{NUMBER})[点时]"
    rf"(?:(?P<minute>{AMOUNT})(?:分钟?)?)?{POWER_OFF}{SUFFIX}"
)
DIGITAL_CLOCK = re.compile(
    rf"{PREFIX}(?P<period>{PERIOD})?(?P<hour>\d{{1,2}}):(?P<minute>\d{{2}}){POWER_OFF}{SUFFIX}"
)
TIME_PHRASE = re.compile(
    rf"(?:{PERIOD})?\d{{1,2}}:\d{{2}}|(?:{PERIOD})?{NUMBER}[点时](?:{MINUTE})?|{AMOUNT}(?:{UNIT})"
)
UNSUPPORTED_TIME = re.compile(
    r"今天|今早|今晚|明天|明早|明晚|后天|次日|翌日|每天|每晚|每早|星期|周[一二三四五六日天]"
    r"|\d{1,2}月\d{1,2}|\d[.．]\d|[负−-]\d"
)
CHINESE_DIGITS = {character: value for value, character in enumerate("零一二三四五六七八九")}
CHINESE_DIGITS.update({"〇": 0, "两": 2})
CHINESE_UNITS = {"十": 10, "百": 100, "千": 1000}
TIME_SYNTAX_HELP = "请用「10秒后关灯」或「下午5点18分关灯」这样的指令。"


@dataclass(frozen=True)
class ShutdownTimer:
    delay_seconds: int = 0
    clock_times: tuple[time, ...] = ()

    def next_clock_time(self, now):
        candidates = [datetime.combine(now.date(), clock) for clock in self.clock_times]
        return min(when if when > now else when + timedelta(days=1) for when in candidates)


def _number(text):
    if text.isdecimal():
        return int(text)
    if all(character in CHINESE_DIGITS for character in text):
        return int("".join(str(CHINESE_DIGITS[character]) for character in text))
    total, digit = 0, None
    for character in text:
        if character in CHINESE_DIGITS:
            digit = CHINESE_DIGITS[character]
        else:
            total += (1 if digit is None else digit) * CHINESE_UNITS[character]
            digit = None
    return total + (digit or 0)


def parse_shutdown_timer(command):
    command = command.replace("：", ":")
    match = DELAY.fullmatch(command)
    if match:
        amount, unit = match.group("amount", "unit")
        scale = {"秒": 1, "分": 60, "小": 3600}[unit.lstrip("个")[0]]
        seconds = scale // 2 if amount == "半" else _number(amount) * scale
        if not 1 <= seconds <= 24 * 3600:
            raise ValueError("关灯倒计时请设在 1 秒到 24 小时之间。")
        return ShutdownTimer(delay_seconds=seconds)

    spoken = SPOKEN_CLOCK.fullmatch(command)
    match = spoken or DIGITAL_CLOCK.fullmatch(command)
    if not match:
        return None
    raw_hour, raw_minute = match.group("hour", "minute")
    hour = _number(raw_hour)
    minute = 30 if raw_minute == "半" else _number(raw_minute or "0")
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("关灯时间无效，请输入 00:00 到 23:59 之间的时间。")
    period = match.group("period")
    if period:
        is_am = period in {"凌晨", "早上", "上午"}
        if hour > 12 and is_am:
            raise ValueError(TIME_SYNTAX_HELP)
        if hour <= 12:
            hour = hour % 12 + (0 if is_am else 12)
    elif spoken and 1 <= hour <= 12:
        return ShutdownTimer(clock_times=(time(hour % 12, minute), time(hour % 12 + 12, minute)))
    return ShutdownTimer(clock_times=(time(hour, minute),))


def is_timer_request(command):
    return ("定时" in command or "倒计时" in command
            or (TIME_PHRASE.search(command) is not None and any(verb in command for verb in "关开熄灭")))


def time_from_timer_request(command):
    # Qwen interprets the action. The schedule is always decoded from the original wording.
    matches = list(TIME_PHRASE.finditer(command))
    if len(matches) != 1 or UNSUPPORTED_TIME.search(command):
        raise ValueError(TIME_SYNTAX_HELP)
    exact_time = matches[0]
    following = command[exact_time.end():]
    if following.startswith(("前", "之前", "以前", "以内", "之内", "半", "秒", ":")):
        raise ValueError(TIME_SYNTAX_HELP)
    timer = parse_shutdown_timer(exact_time.group() + "关灯")
    if timer is None:
        raise ValueError(TIME_SYNTAX_HELP)
    return timer
