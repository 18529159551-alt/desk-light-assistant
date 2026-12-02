import unittest

from desk_light.session import LightSession


class ProtocolDevice:
    def __init__(self):
        self.values = {1: 1, 2: 10, 3: 2700}
        self.commands = []
        self.closed = False
        self.fail_once = False
        self.only_single_property = False

    def get_pkt(self, transaction, props):
        return ("get", *(prop for _service, prop in props))

    def set_pkt(self, transaction, props):
        _service, prop, _type, value = props[0]
        return ("set", prop, int.from_bytes(value, "little"))

    async def req(self, packet, *args, **kwargs):
        self.commands.append(packet)
        if self.fail_once:
            self.fail_once = False
            return None
        action, prop = packet[:2]
        if action == "get":
            props = [prop] if self.only_single_property else packet[1:]
            return {"props": [(2, item, "ok", "type", self.values[item]) for item in props]}
        self.values[prop] = packet[2]
        return {"props": [(2, prop, "code=0")]}

    async def close(self):
        self.closed = True


class LightSessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connections = []

        async def connect():
            device = ProtocolDevice()
            if self.connections:
                device.values.update(self.connections[-1].values)
            self.connections.append(device)
            return device

        self.session = LightSession(connect)
        self.addAsyncCleanup(self.session.close)

    async def test_reuses_connection_and_skips_unchanged_properties(self):
        await self.session.refresh()
        await self.session.apply({"power": 1, "brightness": 12, "temperature": 2700})
        state = await self.session.apply({"brightness": 14})
        self.assertEqual(state, {"power": 1, "brightness": 14, "temperature": 2700})
        self.assertEqual(len(self.connections), 1)
        self.assertEqual([x for x in self.connections[0].commands if x[0] == "set"],
                         [("set", 2, 12), ("set", 2, 14)])

    async def test_refresh_reads_all_properties_in_one_request(self):
        state = await self.session.refresh()
        self.assertEqual(state, {"power": 1, "brightness": 10, "temperature": 2700})
        self.assertEqual(self.connections[0].commands, [("get", 1, 2, 3)])
        await self.session.apply({"brightness": 12})
        self.assertEqual(self.connections[0].commands[-2:], [("set", 2, 12), ("get", 2)])

    async def test_partial_batch_falls_back_to_single_property_reads(self):
        device = ProtocolDevice()
        device.only_single_property = True

        async def connect():
            return device

        session = LightSession(connect)
        self.addAsyncCleanup(session.close)
        expected = {"power": 1, "brightness": 10, "temperature": 2700}
        self.assertEqual(await session.refresh(), expected)
        single_reads = [("get", 1), ("get", 2), ("get", 3)]
        self.assertEqual(device.commands, [("get", 1, 2, 3), *single_reads])
        device.commands.clear()
        self.assertEqual(await session.refresh(), expected)
        self.assertEqual(device.commands, single_reads)

    async def test_reconnects_after_stale_connection_and_confirms_value(self):
        await self.session.refresh()
        self.connections[0].fail_once = True
        result = await self.session.apply({"brightness": 15})
        self.assertEqual(result["brightness"], 15)
        self.assertTrue(self.connections[0].closed)
        self.assertEqual(len(self.connections), 2)

    async def test_validates_whole_request_before_connecting(self):
        with self.assertRaises(ValueError):
            await self.session.apply({"brightness": 20, "temperature": 6600})
        self.assertEqual(self.connections, [])
