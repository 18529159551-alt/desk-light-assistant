import argparse
import asyncio
from collections import Counter

from bleak import BleakClient, BleakScanner

PRODUCT_ID = 35345
XIAOMI = "0000fe95-0000-1000-8000-00805f9b34fb"
MESH = {
    "00001827-0000-1000-8000-00805f9b34fb",
    "00001828-0000-1000-8000-00805f9b34fb",
}
XIAOMI_COMPANY_ID = 0x038F


async def scan(seconds: int, expected_address: str | None, connect: bool) -> None:
    seen = set()
    interesting = {}
    matches = {}

    def receive(device, adv):
        address = device.address.upper()
        seen.add(address)
        name = adv.local_name or device.name or ""
        xiaomi_frames = (adv.service_data.get(XIAOMI, b""),
                         adv.manufacturer_data.get(XIAOMI_COMPANY_ID, b""))
        pids = tuple(sorted({int.from_bytes(frame[2:4], "little")
                             for frame in xiaomi_frames if len(frame) >= 4}))
        services = set(adv.service_uuids) | set(adv.service_data)
        mesh = services & MESH
        exact_name = any(part in name.casefold() for part in ("jjz", "wy0a01", "佼佼者"))
        raw_adv = adv.platform_data[1].adv
        can_connect = raw_adv is not None and raw_adv.is_connectable
        signal = (name, pids, tuple(sorted(s[:8] for s in mesh)), can_connect)
        if pids or mesh or exact_name or XIAOMI_COMPANY_ID in adv.manufacturer_data:
            interesting.setdefault(address, Counter())[signal] += 1
        if address == expected_address or PRODUCT_ID in pids or exact_name:
            matches[address] = (device, can_connect or matches.get(address, (None, False))[1])

    print(f"Scanning {seconds}s for JJZ, MiBeacon PID {PRODUCT_ID}, and Mesh services", flush=True)
    async with BleakScanner(receive):
        await asyncio.sleep(seconds)
    print(f"Nearby BLE advertisers: {len(seen)}")
    print(f"Xiaomi or Mesh candidates: {len(interesting)}")
    for address, signals in sorted(interesting.items()):
        for (name, pids, services, can_connect), count in signals.most_common(4):
            known_name = name if address in matches else ""
            print(f"...{address[-8:]} name={known_name!r} pid={pids} mesh={services} "
                  f"connectable={can_connect} reports={count}")
    print(f"Confirmed target candidates: {len(matches)}", flush=True)

    if not connect or len(matches) != 1:
        return
    device, advertised_connectable = next(iter(matches.values()))
    print(f"Connecting without pairing, advertisement marked connectable={advertised_connectable}", flush=True)
    async with asyncio.timeout(22):
        async with BleakClient(device, pair=False, timeout=12) as client:
            print(f"Connected: {client.is_connected}")
            for service in client.services:
                print(f"Service {service.uuid}")
                for characteristic in service.characteristics:
                    print(f"  Characteristic {characteristic.uuid}: {', '.join(characteristic.properties)}")
            identity = {
                "Device name": "00002a00-0000-1000-8000-00805f9b34fb",
                "Firmware version": "00000004-0000-1000-8000-00805f9b34fb",
            }
            for label, uuid in identity.items():
                data = await client.read_gatt_char(uuid)
                print(f"{label}: {data.rstrip(bytes(1)).decode('ascii', 'backslashreplace')!r}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--address", type=str.upper)
    parser.add_argument("--connect", action="store_true")
    args = parser.parse_args()
    asyncio.run(scan(args.seconds, args.address, args.connect))
