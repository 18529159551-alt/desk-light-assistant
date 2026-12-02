import asyncio
import contextlib

from bleak import BleakError

from ._vendor.miot_ble_specv2 import Client
from .diagnostics import record
from .jjz import PROPERTIES, find_jjz, load_authorization


class DeviceReplyError(RuntimeError):
    pass


async def connect_jjz():
    authorization = load_authorization()
    device = await find_jjz(timeout=10)
    if device is None:
        raise DeviceReplyError("附近没有收到灯带广播。请确认灯带已通电。")
    client = Client(device, authorization, log=lambda _: None)
    try:
        async with asyncio.timeout(29):
            await client.connect()
    except BaseException:
        with contextlib.suppress(Exception):
            await client.close()
        raise
    return client


class LightSession:
    """One authenticated connection. Reads and writes are serialized on its event loop."""

    def __init__(self, connect=connect_jjz):
        self.connect = connect
        self.client = None
        self.state = {}
        self.sequence = 0
        self.batch_reads = None
        self.lock = asyncio.Lock()

    async def close(self):
        async with self.lock:
            await self._disconnect()

    async def _disconnect(self):
        client, self.client = self.client, None
        self.state.clear()
        self.sequence = 0
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()

    async def _exchange(self, build_packet):
        self.sequence += 1
        transaction = self.sequence + 1
        for buffer in ("raw", "notify"):
            items = getattr(self.client, buffer, None)
            if items is not None:
                items.clear()
        reply = await self.client.req(build_packet(transaction), transaction, self.sequence, timeout=3)
        if reply is None:
            raise DeviceReplyError("灯带没有返回确认。")
        return reply.get("props", [])

    async def _read(self, *names):
        requested = {PROPERTIES[name][0]: name for name in names}
        response = await self._exchange(lambda tid: self.client.get_pkt(tid, [(2, pid) for pid in requested]))
        values = {
            requested[item[1]]: item[4] for item in response
            if len(item) == 5 and item[0] == 2 and item[1] in requested and item[2] == "ok"
        }
        missing = [name for name in names if name not in values]
        if missing:
            raise DeviceReplyError(f"灯带未读回 {', '.join(missing)}。")
        self.state.update(values)

    async def _refresh_state(self):
        if self.batch_reads is not False:
            try:
                await self._read(*PROPERTIES)
            except DeviceReplyError:
                # Some firmware only answers single-property requests.
                pass
            else:
                if self.batch_reads is None:
                    record("bluetooth_batch_reads_ready")
                    self.batch_reads = True
                return
        for name in PROPERTIES:
            await self._read(name)
        if self.batch_reads is not False:
            record("bluetooth_single_read_fallback")
            self.batch_reads = False

    async def _write(self, name, value):
        pid, kind, width, _, _ = PROPERTIES[name]
        props = [(2, pid, (kind << 12) | width, value.to_bytes(width, "little"))]
        response = await self._exchange(lambda tid: self.client.set_pkt(tid, props))
        if (2, pid, "code=0") not in response:
            raise DeviceReplyError(f"灯带未接受 {name}。")
        await self._read(name)
        if self.state[name] != value:
            raise DeviceReplyError(f"灯带读回的 {name} 与指令不一致。")

    async def _operate(self, updates, refresh):
        async with self.lock:
            for attempt in range(2):
                try:
                    if self.sequence >= 24000:
                        await self._disconnect()
                    if self.client is None:
                        self.client = await self.connect()
                    if refresh or not self.state:
                        await self._refresh_state()
                    ordered = ("brightness", "temperature", "power")
                    for name in ordered:
                        if name in updates and updates[name] != self.state[name]:
                            await self._write(name, updates[name])
                    return dict(self.state)
                except (BleakError, OSError, TimeoutError, RuntimeError):
                    await self._disconnect()
                    if attempt:
                        raise
                    await asyncio.sleep(0.45)

    async def refresh(self):
        return await self._operate({}, True)

    async def apply(self, updates):
        for name, value in updates.items():
            if name not in PROPERTIES:
                raise ValueError(f"Unsupported light setting: {name}")
            _, _, _, minimum, maximum = PROPERTIES[name]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
        return await self._operate(updates, False)
