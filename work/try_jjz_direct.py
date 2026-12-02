import argparse
import asyncio
import itertools
import json
import logging
import os
import re
import sys
from functools import partial
from pathlib import Path

import win32crypt
from bleak import BleakError

from desk_light._vendor.miot_ble_specv2 import Client
from desk_light.jjz import KEYFILE, MODEL, PROPERTIES, find_jjz, load_authorization


def authorize() -> bytes:
    try:
        from mijiaAPI import mijiaAPI
    except ImportError:
        raise RuntimeError("首次授权缺少 mijiaAPI 组件，请先安装 desk-light-requirements-auth.txt 中的依赖。") from None

    logging.getLogger("mijiaAPI").setLevel(logging.CRITICAL + 1)
    cache = Path(os.environ["LOCALAPPDATA"]) / "MiHome-Windows" / "devices_cache.json"
    try:
        entries = json.loads(cache.read_text(encoding="utf-8"))["devices"]
    except FileNotFoundError:
        raise RuntimeError("没有找到米家 Windows 客户端的设备缓存。请先安装并登录米家 Windows 客户端，"
                           "在其中打开一次这盏灯，再重新授权。") from None
    matching = [entry for entry in entries if entry.get("model") == MODEL and entry.get("did")]
    if len(matching) != 1:
        raise RuntimeError(f"Expected one matching device in the existing local cache, found {len(matching)}")
    api = mijiaAPI()
    if not hasattr(api, "session"):
        raise RuntimeError("No signed-in Xiaomi session on this computer")
    with api.session as session:
        session.post = partial(session.post, timeout=12, allow_redirects=False)
        endpoints = (api.api_base_url, "https://api.io.mi.com/app")
        for endpoint in endpoints:
            api.api_base_url = endpoint
            try:
                data = api._request("/v2/blemesh/query_dev", {"did": matching[0]["did"]}, refresh_token=False)
            except Exception as error:
                match = re.match(r"code:\s*(-?\d+)\b", str(error))
                code = match[1] if match else "unavailable"
                print(f"Authorization at {endpoint} failed ({type(error).__name__}, code {code}).", flush=True)
            else:
                if isinstance(data, dict) and "gatt_ltmk" in data:
                    break
                print(f"Authorization response at {endpoint} did not contain the expected field.", flush=True)
        else:
            raise RuntimeError("Xiaomi did not return Bluetooth authorization with the current client session")

    ltmk = data.get("gatt_ltmk") if isinstance(data, dict) else None
    if not isinstance(ltmk, str) or len(ltmk) != 64:
        raise RuntimeError("Xiaomi did not return a valid Bluetooth authorization for this light")
    try:
        secret = bytes.fromhex(ltmk)
    except ValueError:
        raise RuntimeError("Xiaomi returned an invalid Bluetooth authorization encoding") from None
    KEYFILE.parent.mkdir(parents=True, exist_ok=True)
    KEYFILE.write_bytes(win32crypt.CryptProtectData(secret, MODEL, None, None, None, 1))
    print("The Xiaomi account authorized this light. Saved Windows-encrypted authorization locally.", flush=True)
    return secret


async def run(key: bytes, verify: bool = False, updates: dict | None = None) -> dict:
    device = await find_jjz(timeout=12)
    if device is None:
        raise RuntimeError("The target light did not advertise during this scan")
    client = Client(device, key, log=lambda _message: None)
    counter = itertools.count(1)

    async def read(name):
        property_id = PROPERTIES[name][0]
        count = next(counter)
        transaction = 0x7210 + count
        reply = await client.req(client.get_pkt(transaction, [(2, property_id)]), transaction, count, timeout=5)
        props = reply.get("props", []) if reply else []
        value = next((p[4] for p in props if len(p) == 5 and p[:3] == (2, property_id, "ok")), None)
        if value is None:
            raise RuntimeError(f"No confirmed response for {name}")
        return value

    async def set_and_confirm(name, value):
        property_id, value_type, size, lower, upper = PROPERTIES[name]
        if not lower <= value <= upper:
            raise ValueError(f"{name} must be between {lower} and {upper}")
        count = next(counter)
        transaction = 0x7210 + count
        items = [(2, property_id, (value_type << 12) | size, value.to_bytes(size, "little"))]
        reply = await client.req(client.set_pkt(transaction, items), transaction, count, timeout=5)
        if not reply or (2, property_id, "code=0") not in reply.get("props", []):
            raise RuntimeError(f"No successful write acknowledgement for {name}")
        actual = await read(name)
        if actual != value:
            raise RuntimeError(f"{name} readback was {actual}, expected {value}")
        return actual

    print("Connecting to the JJZ light over Bluetooth.", flush=True)
    try:
        try:
            await client.connect()
        except BleakError:
            await client.close()
            await asyncio.sleep(0.75)
            client = Client(device, key, log=lambda _message: None)
            await client.connect()
        if updates:
            for name, value in updates.items():
                await set_and_confirm(name, value)
        baseline = {name: await read(name) for name in PROPERTIES}
        print(f"Current state: {baseline}", flush=True)
        if verify:
            targets = {
                "brightness": 12 if baseline["brightness"] != 12 else 20,
                "temperature": 3200 if baseline["temperature"] != 3200 else 3600,
                "power": 1 - baseline["power"],
            }
            for name, value in targets.items():
                try:
                    actual = await set_and_confirm(name, value)
                    print(f"Verified {name}: {baseline[name]} -> {actual}", flush=True)
                    await asyncio.sleep(0.35)
                finally:
                    restored = await set_and_confirm(name, baseline[name])
                    print(f"Restored {name}: {restored}", flush=True)
            final = {name: await read(name) for name in PROPERTIES}
            if final != baseline:
                raise RuntimeError(f"State did not return to baseline: {final}")
            print(f"Verified and restored all settings: {final}", flush=True)
        return baseline
    finally:
        await client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Direct Bluetooth control for the identified JJZ light")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--power", type=int, choices=(0, 1))
    parser.add_argument("--brightness", type=int)
    parser.add_argument("--temperature", type=int)
    args = parser.parse_args()
    updates = {name: getattr(args, name) for name in PROPERTIES if getattr(args, name) is not None}
    for name, value in updates.items():
        if not PROPERTIES[name][3] <= value <= PROPERTIES[name][4]:
            parser.error(f"{name} must be within {PROPERTIES[name][3]}–{PROPERTIES[name][4]}")
    if updates and args.verify:
        parser.error("Use --verify by itself")
    try:
        key = load_authorization() if KEYFILE.exists() else authorize()
        asyncio.run(run(key, args.verify, updates))
    except Exception as error:
        sys.exit(f"{type(error).__name__}: {error}")
