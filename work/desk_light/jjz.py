import re

import win32crypt
from bleak import BleakScanner
from pywintypes import error as Win32Error

from .paths import DATA_DIR


MODEL = "jjz.light.wy0a01"
KEYFILE = DATA_DIR / "jjz-ble-authorization.dpapi"
DEVICE_FILE = DATA_DIR / "jjz-ble-device.txt"
PROPERTIES = {
    "power": (1, 0, 1, 0, 1),
    "brightness": (2, 1, 1, 1, 100),
    "temperature": (3, 3, 2, 2700, 6500),
}


def load_authorization() -> bytes:
    try:
        encrypted = KEYFILE.read_bytes()
    except FileNotFoundError:
        raise ValueError("此 Windows 用户还没有灯带授权，请先完成本机授权。") from None
    try:
        key = win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1]
    except Win32Error:
        raise ValueError("无法读取本机灯带授权，请确认当前 Windows 用户或重新授权。") from None
    if len(key) != 32:
        raise ValueError("本机灯带授权格式不正确，请重新授权。")
    return key


async def find_jjz(*, timeout):
    def matches_model(device, advertisement):
        return (advertisement.local_name or device.name or "").casefold() == MODEL

    try:
        selector = DEVICE_FILE.read_text(encoding="utf-8-sig").strip().upper()
    except FileNotFoundError:
        selector = ""
    if selector:
        if not re.fullmatch(r"[0-9A-F]{2}(?::[0-9A-F]{2}){2,5}", selector):
            raise ValueError("灯带地址配置有误，请检查 jjz-ble-device.txt。")

        def matches_selected_device(device, advertisement):
            address = device.address.upper()
            return matches_model(device, advertisement) and (address == selector or address.endswith(":" + selector))

        return await BleakScanner.find_device_by_filter(matches_selected_device, timeout=timeout)

    nearby = await BleakScanner.discover(timeout=timeout, return_adv=True)
    matching = [device for device, advertisement in nearby.values() if matches_model(device, advertisement)]
    if len(matching) > 1:
        raise ValueError("发现多盏同型号灯带，请在本机 jjz-ble-device.txt 中填写要控制的灯带地址。")
    return matching[0] if matching else None
