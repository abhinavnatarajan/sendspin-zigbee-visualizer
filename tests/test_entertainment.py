"""Validate entertainment packets with no radio or external service."""

import asyncio
import struct
from unittest.mock import AsyncMock, Mock

import pytest

from sendspin_zigbee_visualizer import frames as zcl
from sendspin_zigbee_visualizer.entertainment import Entertainment, LightsBusyError
from sendspin_zigbee_visualizer.models import LightColor, Target, to_xy
from sendspin_zigbee_visualizer.transport import Reply, Transport, ZigguratError

FIRST = Target(0, "01:02:03:04:05:06:07:08", 112, 3, "light.one")
SECOND = Target(2, "01:02:03:04:05:06:07:09", 114, 27, "light.two")


def _answers(nwk, endpoint, cluster, asdu, response):
    assert endpoint == (3 if nwk == FIRST.nwk else 27)
    assert response == zcl.ZCL_CMD_READ_ATTRIBUTES_RESPONSE
    header, _ = zcl.parse_zcl(asdu)
    assert header.manufacturer == (0x100B if cluster >= 0xFC00 else None)
    attrs = {
        zcl.CLUSTER_ON_OFF: bytes.fromhex("0000 00 10 01"),
        zcl.CLUSTER_LEVEL: bytes.fromhex("0000 00 20 44"),
        zcl.CLUSTER_COLOR: bytes.fromhex("0800 00 30 01 0300 00 21 1234 0400 00 21 5678"),
        zcl.CLUSTER_VENDOR_STATE: b"",
        zcl.CLUSTER_ENTERTAINMENT: bytes.fromhex("0100 00 10 00 0500 00 20 27"),
    }
    return Reply(attrs[cluster], -83 if nwk == FIRST.nwk else -51)


@pytest.fixture
def client():
    client = Mock(spec=Transport, connected=True)
    client.next_tsn.return_value = 1
    client.request = AsyncMock(side_effect=_answers)
    client.deliver = AsyncMock(return_value=True)
    return client


async def test_proxy_and_endpoint_restore(client):
    stream = Entertainment(client, [FIRST, SECOND])
    await stream.start()
    try:
        assert stream.is_streaming
        first, second = LightColor(0, 65535, 0, 0), LightColor(2, 0, 15000, 10000)
        stream.send([LightColor(0, 50, 10, 20)])
        stream.send([first, LightColor(1, 1, 1, 1), second])
        async with asyncio.timeout(1):
            while not any(not call.kwargs["aps_ack"] for call in client.deliver.await_args_list):
                await asyncio.sleep(0.001)
        streams = [c for c in client.deliver.await_args_list if not c.kwargs["aps_ack"]]
        assert streams[0].args[:3] == (SECOND.nwk, SECOND.endpoint, 0xFC01)
        header, body = zcl.parse_zcl(streams[0].args[3])
        assert header.command == 1 and header.manufacturer == 0x100B
        assert struct.unpack_from("<I", body)[0] > 0
        expected = b""
        for target, color in [(FIRST, first), (SECOND, second)]:
            x, y, brightness = to_xy(color, vivid=True)
            expected += zcl.light_record(target.nwk, round(brightness * 2047), x, y)
        assert body[6:] == expected
    finally:
        await stream.aclose()
    assert not stream.is_streaming
    client.close.assert_not_called()
    for target in [FIRST, SECOND]:
        calls = [
            c
            for c in client.deliver.await_args_list
            if c.args[0] == target.nwk and c.kwargs["aps_ack"]
        ]
        assert all(c.args[1] == target.endpoint for c in calls)
        assert calls[-3].args[3] == zcl.move_to_color(1, 0x3412, 0x7856, 4)
        assert calls[-2].args[3] == zcl.move_to_level_with_on_off(1, 0x44, 4)
        assert calls[-1].args[3] == zcl.write_attribute_uint8(1, 5, 0x27, manufacturer=0x100B)


@pytest.mark.parametrize(
    ("cluster", "result", "error"),
    [
        (0xFC01, Reply(bytes.fromhex("0100 00 10 01"), -66), LightsBusyError),
        (0xFC01, None, RuntimeError),
        (6, Reply(bytes.fromhex("0000 00 10 00"), -66), RuntimeError),
        (8, None, RuntimeError),
    ],
)
async def test_preflight_does_not_write(client, cluster, result, error):
    def reply(nwk, endpoint, requested, *args):
        if nwk == SECOND.nwk and requested == cluster:
            return result
        return _answers(nwk, endpoint, requested, *args)

    client.request.side_effect = reply
    stream = Entertainment(client, [FIRST, SECOND])
    with pytest.raises(error):
        await stream.start()
    await stream.aclose()
    client.deliver.assert_not_called()


async def test_failed_start_restores_balance(client):
    client.deliver.return_value = False
    stream = Entertainment(client, [FIRST])
    with pytest.raises(ZigguratError, match="acknowledged"):
        await stream.start()
    await stream.aclose()
    assert client.deliver.await_args.args[3] == zcl.write_attribute_uint8(
        1, 5, 0x27, manufacturer=0x100B
    )
