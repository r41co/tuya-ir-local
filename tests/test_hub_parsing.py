"""Frame parsing tests.

These cover the two protocol quirks that would silently break learning:
  * 3.5 STATUS payloads carry a 15-byte header before the JSON body
  * dps is nested under 'data' on those reports, not at top level
Both shapes are taken from real captures off the hub.
"""
import json

import pytest
from tinytuya.core.header import PREFIX_6699_VALUE
from tinytuya.core.message_helper import TuyaMessage, pack_message

from custom_components.tuya_ir.hub import _extract_dps, _iter_reports

KEY = b"0123456789abcdef"
IV = b"0123456789ab"


def _frame(payload: bytes, cmd: int = 0x08) -> bytes:
    return pack_message(
        TuyaMessage(1, cmd, 0, payload, 0, True, PREFIX_6699_VALUE, IV), hmac_key=KEY
    )


def _report(dps: dict) -> bytes:
    body = json.dumps({"protocol": 4, "t": 1, "data": {"dps": dps}}).encode()
    # Real 3.5 reports prepend a 15-byte protocol header before the JSON.
    return _frame(b"3.5" + b"\x00" * 9 + b"\x00\x00\x01" + body)


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        # Exactly the shape the hub sent when reporting a learned code.
        ({"protocol": 4, "t": 1, "data": {"dps": {"202": "sSJMEZMC"}}}, {"202": "sSJMEZMC"}),
        ({"dps": {"1": "study"}}, {"1": "study"}),
        ({"t": 1}, {}),
        ({"data": "not-a-dict"}, {}),
        ("garbage", {}),
        (None, {}),
    ],
)
def test_extract_dps(obj, expected):
    assert _extract_dps(obj) == expected


def test_header_prefixed_payload_parses():
    got = list(_iter_reports(_report({"202": "ABCDEFGHIJ"}), KEY))
    assert len(got) == 1
    assert _extract_dps(got[0]) == {"202": "ABCDEFGHIJ"}


def test_concatenated_frames_in_one_read():
    """Two frames can arrive in a single TCP read; both must be decoded."""
    raw = _report({"202": "AAAAAAAAAA"}) + _report({"202": "BBBBBBBBBB"})
    codes = [_extract_dps(o)["202"] for o in _iter_reports(raw, KEY)]
    assert codes == ["AAAAAAAAAA", "BBBBBBBBBB"]


def test_bare_ack_yields_nothing():
    """Empty-payload ACKs must not be mistaken for reports."""
    assert list(_iter_reports(_frame(b"", cmd=0x0D), KEY)) == []


def test_garbage_yields_nothing():
    assert list(_iter_reports(b"\x00" * 64, KEY)) == []


def test_wrong_key_yields_nothing():
    assert list(_iter_reports(_report({"202": "X" * 12}), b"f" * 16)) == []


def test_truncated_frame_does_not_raise():
    """A partial read must be dropped, not crash the worker loop."""
    raw = _report({"202": "ABCDEFGHIJ"})
    assert list(_iter_reports(raw[:-10], KEY)) == []


# --- transport: which DP layout the hub speaks ------------------------------


def _hub(control_type):
    from custom_components.tuya_ir.hub import TuyaIRHub

    return TuyaIRHub(
        host="192.168.1.65",
        device_id="bfa1b2c3d4e5f60718293a",
        local_key="0123456789abcdef",
        protocol=3.5,
        control_type=control_type,
    )


@pytest.mark.parametrize("control_type", [1, 2])
def test_control_type_is_passed_explicitly(control_type):
    """Left unset, tinytuya probes via a status query -- which these hubs refuse.

    That probe would block during construction only to fail, so the type must
    always be handed over rather than detected.
    """
    from unittest.mock import patch

    with patch("custom_components.tuya_ir.hub.IRRemoteControlDevice") as device:
        _hub(control_type)._make_device()

    assert device.call_args.kwargs["control_type"] == control_type
    assert device.call_args.kwargs["version"] == 3.5


def test_send_uses_the_raw_base64_form():
    """Not head/key: tinytuya only emits head type 1, which mangles Gree timings."""
    from unittest.mock import MagicMock, patch

    with patch("custom_components.tuya_ir.hub.IRRemoteControlDevice"):
        hub = _hub(1)
        hub._device = MagicMock()
        hub._tx("kSPJEXgCrwZ4Ak")

    hub._device.send_command.assert_called_once_with(
        "send", {"base64_code": "kSPJEXgCrwZ4Ak"}
    )


def test_study_is_exited_before_it_is_armed():
    """A hub already listening ignores a second 'study', so arming must reset it."""
    from unittest.mock import MagicMock, patch

    with patch("custom_components.tuya_ir.hub.IRRemoteControlDevice"):
        hub = _hub(2)
        hub._device = MagicMock()
        with patch("custom_components.tuya_ir.hub.time.sleep"):
            hub._arm_study()

    assert hub._device.study_end.called
    assert hub._device.study_start.called
    assert hub._study_armed is True
