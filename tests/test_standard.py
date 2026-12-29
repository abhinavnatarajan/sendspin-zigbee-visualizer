"""Exercise ZCL snapshots, rate limiting, addressing and restoration with a fake radio."""

import asyncio
import struct
from types import SimpleNamespace

import pytest

from sendspin_zigbee_visualizer.models import LightColor, Target
from sendspin_zigbee_visualizer.standard import Standard

FIRST = Target(3, "00:17:88:01:00:00:00:01", 0x1234, 17, "light.desk")
SECOND = Target(4, FIRST.ieee, FIRST.nwk, 42, "light.table")
RED = LightColor(3, 65535, 0, 0)
BLUE = LightColor(3, 0, 0, 65535)


class Radio:
    connected = True
    power = 1
    capabilities = 8
    mode = 1
    success = True

    def __init__(self):
        self.requests = []
        self.writes = []
        self.times = []
        self.tsn = 0

    def next_tsn(self):
        self.tsn += 1
        return self.tsn

    async def request(self, nwk, endpoint, cluster, asdu, response):
        self.requests.append((nwk, endpoint, cluster))
        assert response == 1 and asdu[:3] == bytes([0, self.tsn, 0])
        if cluster == 6:
            assert asdu[3:] == bytes(2)
            payload = struct.pack("<HBBB", 0, 0, 0x10, self.power)
        elif cluster == 8:
            assert asdu[3:] == bytes(2)
            payload = struct.pack("<HBBB", 0, 0, 0x20, 90)
        else:
            assert cluster == 0x300
            assert set(struct.unpack("<5H", asdu[3:])) == {0x400A, 8, 3, 4, 7}
            payload = (
                struct.pack("<HBBH", 0x400A, 0, 0x19, self.capabilities)
                + struct.pack("<HBBB", 8, 0, 0x30, self.mode)
                + struct.pack("<HBBH", 3, 0, 0x21, 19000)
                + struct.pack("<HBBH", 4, 0, 0x21, 20000)
                + struct.pack("<HBBH", 7, 0, 0x21, 280)
            )
        return SimpleNamespace(payload=payload, status=0)

    async def deliver(self, nwk, endpoint, cluster, asdu, *, aps_ack):
        self.times.append(asyncio.get_running_loop().time())
        assert nwk == FIRST.nwk and asdu[:2] == bytes([0x11, self.tsn])
        self.writes.append((endpoint, cluster, asdu[2:], aps_ack))
        return self.success

    async def wait(self, count):
        async with asyncio.timeout(2):
            while len(self.writes) < count:
                await asyncio.sleep(0.005)


async def test_addressing_coalescing_and_restore():
    radio = Radio()
    session = Standard(radio, [FIRST, SECOND])
    await session.start()
    assert session.is_streaming
    assert radio.requests == [
        (FIRST.nwk, endpoint, cluster) for endpoint in (17, 42) for cluster in (6, 8, 0x300)
    ]
    try:
        # The latest rendered state wins. An unrelated channel must never receive a write.
        session.send([BLUE, LightColor(0, 255, 0, 0)])
        session.send([RED, LightColor(4, 0, 0, 32768)])
        await radio.wait(4)
        assert [tx[:2] for tx in radio.writes] == [(17, 8), (17, 0x300), (42, 8), (42, 0x300)]
        assert radio.writes[0][2] == bytes([0, 254, 1, 0])
        assert radio.writes[2][2] == bytes([0, 127, 1, 0])
        cmd, x, y, transition = struct.unpack("<BHHH", radio.writes[1][2])
        assert cmd == 7 and transition == 1
        assert (x / 65536, y / 65536) == pytest.approx((0.64, 0.33), abs=0.001)
        assert all(not tx[-1] for tx in radio.writes)
        assert all(b - a >= 0.08 for a, b in zip(radio.times, radio.times[1:], strict=False))
        session.send([LightColor(3, 65534, 0, 0)])
        await asyncio.sleep(0.12)
        assert len(radio.writes) == 4
    finally:
        await session.aclose()
    assert radio.writes[4:] == [
        (ep, cluster, payload, True)
        for ep in (17, 42)
        for cluster, payload in [
            (0x300, struct.pack("<BHHH", 7, 19000, 20000, 4)),
            (8, bytes([0, 90, 4, 0])),
        ]
    ]
    assert not session.is_streaming and radio.connected


async def test_off_lamp_is_never_touched():
    radio = Radio()
    radio.power = 0
    session = Standard(radio, [FIRST])
    await session.start()
    session.send([RED])
    await asyncio.sleep(0.02)
    await session.aclose()
    assert radio.requests == [(FIRST.nwk, FIRST.endpoint, 6)]
    assert not radio.writes


async def test_temperature_restoration():
    radio = Radio()
    radio.mode = 2
    radio.capabilities = 24
    session = Standard(radio, [FIRST])
    await session.start()
    session.send([RED])
    await radio.wait(2)
    await session.aclose()
    assert radio.writes[2] == (17, 0x300, struct.pack("<BHH", 10, 280, 4), True)


async def test_no_xy_no_writes():
    radio = Radio()
    radio.capabilities = 16
    session = Standard(radio, [FIRST])
    with pytest.raises(ValueError, match="XY"):
        await session.start()
    await session.aclose()
    assert not radio.writes


async def test_loss_stops_sender_and_restores_only_affected_cluster():
    radio = Radio()
    radio.success = False
    session = Standard(radio, [FIRST])
    await session.start()
    session.send([LightColor(3, 0, 0, 0)])
    await radio.wait(1)
    assert not session.is_streaming
    radio.success = True
    await session.aclose()
    assert radio.writes == [
        (17, 8, bytes([0, 1, 1, 0]), False),
        (17, 8, bytes([0, 90, 4, 0]), True),
    ]
