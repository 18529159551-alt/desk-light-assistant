import ctypes
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, Qt, QTimer
from PySide6.QtGui import QKeySequence


WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
HOTKEY_IDS = (0x0D51, 0x0D52)
MODIFIERS = (
    (Qt.KeyboardModifier.AltModifier, 0x0001, 0x12),
    (Qt.KeyboardModifier.ControlModifier, 0x0002, 0x11),
    (Qt.KeyboardModifier.ShiftModifier, 0x0004, 0x10),
)
REQUIRED_MODIFIERS = Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ControlModifier
ALLOWED_MODIFIERS = REQUIRED_MODIFIERS | Qt.KeyboardModifier.ShiftModifier
AVAILABLE_KEYS = {
    **{code: code for code in range(ord("0"), ord("9") + 1)},
    **{code: code for code in range(ord("A"), ord("Z") + 1)},
    **{Qt.Key.Key_F1.value + offset: 0x70 + offset for offset in range(24) if offset != 11},
}
SHORTCUT_FORMAT = QKeySequence.SequenceFormat.PortableText

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short


def shortcut_codes(shortcut):
    sequence = QKeySequence.fromString(shortcut, SHORTCUT_FORMAT)
    if sequence.count() == 1:
        combination = sequence[0]
        modifiers = combination.keyboardModifiers()
        virtual_key = AVAILABLE_KEYS.get(combination.key().value)
        if modifiers & REQUIRED_MODIFIERS and not modifiers & ~ALLOWED_MODIFIERS and virtual_key is not None:
            return MOD_NOREPEAT | sum(flag for modifier, flag, _ in MODIFIERS if modifiers & modifier), virtual_key
    raise ValueError("语音快捷键请使用 Ctrl 或 Alt，搭配字母、数字或功能键（F12 除外）。也可加 Shift。")


class GlobalVoiceHotkey(QAbstractNativeEventFilter):
    def __init__(self, app, on_press, on_release):
        super().__init__()
        self.app = app
        self.on_press = on_press
        self.on_release = on_release
        self.shortcut = ""
        self.registration = None
        self.keys = ()
        self.held_keys = ()
        self.release_timer = QTimer(interval=20, timerType=Qt.TimerType.PreciseTimer)
        self.release_timer.timeout.connect(self.check_release)
        app.installNativeEventFilter(self)

    def set_shortcut(self, shortcut):
        if self.shortcut == shortcut:
            return
        old_registration = self.registration
        registration = None
        keys = ()
        if shortcut:
            modifiers, key = shortcut_codes(shortcut)
            keys = (key, *(vk for _, flag, vk in MODIFIERS if modifiers & flag))
            # Register the replacement first so a conflicting shortcut leaves the old one available.
            registration = HOTKEY_IDS[1] if old_registration == HOTKEY_IDS[0] else HOTKEY_IDS[0]
            if not user32.RegisterHotKey(None, registration, modifiers, key):
                error = ctypes.get_last_error()
                if error == ERROR_HOTKEY_ALREADY_REGISTERED:
                    raise ValueError("这组语音快捷键已被占用，请换一组。")
                raise ValueError(f"语音快捷键无法注册（Windows 错误 {error}），请换一组。")
        if old_registration is not None:
            user32.UnregisterHotKey(None, old_registration)
        self.registration = registration
        self.keys = keys
        self.shortcut = shortcut

    def nativeEventFilter(self, event_type, message):
        if self.registration is not None and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            event = wintypes.MSG.from_address(int(message))
            if not event.hWnd and event.message == WM_HOTKEY and event.wParam == self.registration:
                registration = self.registration
                QTimer.singleShot(0, lambda: self.begin_hold(registration))
                return True, 0
        return False, 0

    def begin_hold(self, registration):
        keys = self.keys
        if registration != self.registration or self.held_keys or not self.keys_down(keys):
            return
        if self.on_press():
            self.held_keys = keys
            self.check_release()
            if self.held_keys:
                self.release_timer.start()

    @staticmethod
    def keys_down(keys):
        return all(user32.GetAsyncKeyState(key) & 0x8000 for key in keys)

    def check_release(self):
        if not self.keys_down(self.held_keys):
            self.release_timer.stop()
            self.held_keys = ()
            self.on_release()

    def close(self):
        self.release_timer.stop()
        self.held_keys = ()
        self.set_shortcut("")
        self.app.removeNativeEventFilter(self)
