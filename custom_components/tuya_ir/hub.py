"""Serialized transport to a Tuya IR hub.

Tuya devices accept only ONE TCP connection, so every entity in this
integration has to share a single socket. That is enforced here by giving one
background thread sole ownership of the connection; entities submit work to it
through a queue and block on an Event (from an executor thread, never the event
loop).

Sends and study mode go through tinytuya's `IRRemoteControlDevice`, which knows
both Tuya DP layouts -- DP 201/202 and the newer DP 1-13 spread -- so supporting
the second kind of hub costs nothing here. The threaded reader below is the part
tinytuya does not provide, and the part these hubs require.

Two device behaviours drive the design:

  * The hub hangs up shortly after ACKing a command, so the session must be
    kept alive with periodic heartbeats and re-established on drop.
  * Learned codes are reported ASYNCHRONOUSLY on DP 202. If nothing is
    connected and listening at that moment, the code is lost -- which is why
    learning and repeating both require the persistent reader below.
"""
from __future__ import annotations

import json
import logging
import queue
import select
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice
from tinytuya.core.message_helper import parse_header, unpack_message

from .const import (
    DEFAULT_CONTROL_TYPE,
    DP_LEARN_CANDIDATES,
    HEARTBEAT_INTERVAL,
    RECONNECT_DELAY,
    SUPPRESS_AFTER_TX,
)

_LOGGER = logging.getLogger(__name__)


class TuyaIRError(Exception):
    """Transport failure talking to the hub."""


@dataclass
class _Send:
    code: str
    repeat: int = 1
    delay: float = 0.4
    done: threading.Event = field(default_factory=threading.Event)
    error: Exception | None = None


@dataclass
class _Learn:
    deadline: float
    done: threading.Event = field(default_factory=threading.Event)
    code: str | None = None


def _iter_reports(raw: bytes, key: bytes):
    """Decode possibly-concatenated frames into JSON objects.

    Protocol 3.5 status reports prepend a 15-byte header ("3.5" plus sequence
    bytes) before the JSON body, so the body is located by its first brace
    rather than assumed to start at offset zero. Bare ACKs have an empty
    payload and are skipped.
    """
    buf = raw
    while len(buf) >= 20:
        try:
            hdr = parse_header(buf)
        except Exception:  # noqa: BLE001 - desynced stream, drop the remainder
            return
        frame, buf = buf[: hdr.total_length], buf[hdr.total_length :]
        try:
            msg = unpack_message(frame, hmac_key=key)
        except Exception:  # noqa: BLE001 - undecodable frame, try the next
            continue
        if not msg.payload:
            continue
        brace = msg.payload.find(b"{")
        if brace < 0:
            continue
        try:
            yield json.loads(msg.payload[brace:].decode("utf8"))
        except Exception:  # noqa: BLE001
            continue


def _extract_dps(obj: dict) -> dict:
    """dps sits under 'data' on 3.5 reports but at top level on other frames."""
    if not isinstance(obj, dict):
        return {}
    if isinstance(obj.get("dps"), dict):
        return obj["dps"]
    data = obj.get("data")
    if isinstance(data, dict) and isinstance(data.get("dps"), dict):
        return data["dps"]
    return {}


class TuyaIRHub:
    """Owns the connection to one IR hub."""

    def __init__(
        self,
        host: str,
        device_id: str,
        local_key: str,
        protocol: float = 3.5,
        control_type: int = DEFAULT_CONTROL_TYPE,
        on_availability: Callable[[bool], None] | None = None,
        on_repeat: Callable[[str], None] | None = None,
    ) -> None:
        self._host = host
        self._device_id = device_id
        self._local_key = local_key
        self._protocol = protocol
        self._control_type = control_type
        self._on_availability = on_availability
        self._on_repeat = on_repeat

        self._queue: queue.Queue[_Send] = queue.Queue()
        self._learn: _Learn | None = None
        self._learn_lock = threading.Lock()

        self._repeater = False
        self._study_armed = False
        self._suppress_until = 0.0
        self._available = False

        self._device: IRRemoteControlDevice | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------------------------------------------------------------- public

    @property
    def available(self) -> bool:
        return self._available

    @property
    def repeater_enabled(self) -> bool:
        return self._repeater

    def set_repeater(self, enabled: bool) -> None:
        """Enable/disable listen-and-retransmit. Picked up by the worker."""
        self._repeater = enabled

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name=f"tuya_ir[{self._host}]", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._thread = None

    def send(self, code: str, repeat: int = 1, delay: float = 0.4,
             timeout: float = 20.0) -> None:
        """Transmit a base64 IR code. Blocking -- call from an executor."""
        cmd = _Send(code=code, repeat=max(1, repeat), delay=delay)
        self._queue.put(cmd)
        if not cmd.done.wait(timeout):
            raise TuyaIRError("Timed out waiting for the hub to transmit")
        if cmd.error:
            raise TuyaIRError(str(cmd.error)) from cmd.error

    def learn(self, timeout: float = 30.0) -> str | None:
        """Arm study mode and wait for one code. Blocking -- use an executor."""
        with self._learn_lock:
            if self._learn and not self._learn.done.is_set():
                raise TuyaIRError("A learning session is already in progress")
            cmd = _Learn(deadline=time.time() + timeout)
            self._learn = cmd
        cmd.done.wait(timeout + 5)
        return cmd.code

    def test_connection(self) -> None:
        """Verify host/id/key by completing a session negotiation.

        This hub never answers status queries, so a successful DP_QUERY cannot
        be used as the check. Negotiating a session key is the right test: the
        device can only derive one if our local key is correct.
        """
        dev = self._make_device()
        try:
            dev.heartbeat(nowait=True)
            if dev.socket is None:
                raise TuyaIRError("Could not open a session with the hub")
            if dev.local_key == self._local_key.encode():
                raise TuyaIRError(
                    "Session key negotiation did not complete -- check the local key"
                )
        finally:
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass

    # --------------------------------------------------------------- internal

    def _make_device(self) -> IRRemoteControlDevice:
        """Build the transport.

        `IRRemoteControlDevice` knows both DP layouts, so routing sends and
        study mode through it is what makes control-type-2 hubs work without a
        second protocol implementation here.

        `control_type` is always passed explicitly: left unset, the constructor
        calls `detect_control_type()`, which probes via a status query -- and
        this class of hub refuses status queries, so it would block during
        construction only to fail.
        """
        dev = IRRemoteControlDevice(
            self._device_id,
            self._host,
            self._local_key,
            version=self._protocol,
            control_type=self._control_type,
        )
        dev.set_socketTimeout(5)
        dev.set_socketRetryLimit(1)
        dev.set_socketPersistent(True)
        return dev

    def _set_available(self, value: bool) -> None:
        if value != self._available:
            self._available = value
            if self._on_availability:
                self._on_availability(value)

    def _tx(self, code: str) -> None:
        assert self._device is not None
        # Raw base64 rather than the head/key form: tinytuya's
        # pulses_to_head_key() only emits head type 1, which forces the bit mark
        # and the zero space to share a duration. Protocols where they differ
        # (Gree among them) come back quantised and wrong.
        self._device.send_command("send", {"base64_code": code})
        self._suppress_until = time.time() + SUPPRESS_AFTER_TX

    def _arm_study(self) -> None:
        assert self._device is not None
        # Exit first: a hub already in study mode ignores a second 'study'.
        self._device.study_end()
        time.sleep(0.3)
        self._device.study_start()
        self._study_armed = True

    def _disarm_study(self) -> None:
        assert self._device is not None
        self._device.study_end()
        self._study_armed = False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._device = self._make_device()
                self._device.heartbeat(nowait=True)
                if self._device.socket is None:
                    raise TuyaIRError("connection refused")
                self._study_armed = False
                self._set_available(True)
                _LOGGER.debug("Connected to Tuya IR hub at %s", self._host)

                last_hb = time.time()
                while not self._stop.is_set():
                    last_hb = self._iterate(last_hb)
            except Exception as err:  # noqa: BLE001 - any failure -> reconnect
                if not self._stop.is_set():
                    _LOGGER.debug("Hub %s connection lost: %s", self._host, err)
                self._set_available(False)
                self._close()
                self._stop.wait(RECONNECT_DELAY)

    def _close(self) -> None:
        if self._device is not None:
            try:
                self._device.close()
            except Exception:  # noqa: BLE001
                pass
        self._device = None

    def _iterate(self, last_hb: float) -> float:
        """One pass: outbound sends, study arming, inbound frames, heartbeat."""
        assert self._device is not None

        # 1. Outbound transmissions take priority.
        while True:
            try:
                cmd = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                if self._study_armed:
                    self._disarm_study()      # cannot transmit while listening
                for i in range(cmd.repeat):
                    self._tx(cmd.code)
                    if i + 1 < cmd.repeat:
                        time.sleep(cmd.delay)
            except Exception as err:  # noqa: BLE001
                cmd.error = err
                cmd.done.set()
                raise
            cmd.done.set()

        # 2. Study mode is armed whenever something wants to hear IR.
        learn = self._learn
        learn_active = bool(learn and not learn.done.is_set() and time.time() < learn.deadline)
        if learn and not learn_active and not learn.done.is_set():
            learn.done.set()                  # timed out with nothing captured
        want_study = self._repeater or learn_active
        if want_study and not self._study_armed:
            self._arm_study()
        elif not want_study and self._study_armed:
            self._disarm_study()

        # 3. Inbound frames.
        sock = self._device.socket
        if sock is None:
            raise TuyaIRError("socket closed")
        ready, _, _ = select.select([sock], [], [], 0.2)
        if ready:
            raw = sock.recv(8192)
            if not raw:
                raise TuyaIRError("device closed the connection")
            for obj in _iter_reports(raw, self._device.local_key):
                dps = _extract_dps(obj)
                for dp in DP_LEARN_CANDIDATES:
                    value = dps.get(dp)
                    if isinstance(value, str) and len(value) > 8:
                        self._handle_code(value)
                        break

        # 4. Keep the session alive.
        if time.time() - last_hb >= HEARTBEAT_INTERVAL:
            self._device.heartbeat(nowait=True)
            last_hb = time.time()
        return last_hb

    def _handle_code(self, code: str) -> None:
        """A code arrived on DP 202."""
        # The hub leaves study mode once it reports, so re-arm on the next pass.
        self._study_armed = False

        # The emitter sits inches from the receiver, so the hub hears its own
        # output. Without this guard the repeater would feed itself forever.
        if time.time() < self._suppress_until:
            _LOGGER.debug("Ignoring self-echo from %s", self._host)
            return

        learn = self._learn
        if learn and not learn.done.is_set():
            learn.code = code
            learn.done.set()
            return

        if self._repeater:
            _LOGGER.debug("Repeating %d-char code", len(code))
            try:
                self._disarm_study()
                self._tx(code)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Failed to repeat code")
                return
            if self._on_repeat:
                self._on_repeat(code)
