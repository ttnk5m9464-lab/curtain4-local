"""A narrow Curtain Track 4 client for an existing single or paired group.

Protocol basis: KifKick/ha-switchbot-ble docs/curtain-track-4.md, commit
246ea17e26f5d7ef6cc7c7109eb89e4a71fec1f2, MIT (see vendor/LICENSE).
Only read status, set position and stop are exposed. No calibration or clock
writes; grouping must remain configured in the official app.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .vendor.connection import Connection
from .vendor.crypto import Session, SESSION_REQUEST, check_key
from .vendor.errors import OperationError

SERVICE_UUIDS = ("0000fd3d-0000-1000-8000-00805f9b34fb", "00000d00-0000-1000-8000-00805f9b34fb")
OK = {0x01, 0x06, 0x0E}

@dataclass(frozen=True)
class State:
    position: int
    moving: bool
    calibrated: bool
    chain_length: int
    group_master: bool = False

def service_matches(service_data: dict) -> bool:
    """Only these exact normal/pairing product identifiers, never Curtain 3."""
    for uuid in SERVICE_UUIDS:
        b = service_data.get(uuid)
        if b and len(b) >= 7 and b[0] & 0x7f == 0 and b[3:7] in (b"\x00\x10\xc8\xe0", b"\x01\x10\xc8\xe0"):
            return True
    return False

def parse_state(service_data, manufacturer_data, *, known_device=False):
    """Allow manufacturer-only updates only for a previously validated address."""
    if not service_matches(service_data):
        if not known_device or any(u in service_data for u in SERVICE_UUIDS):
            return None
    b = manufacturer_data.get(2409)
    if not b or len(b) < 13:
        return None
    wire = b[8] & 0x7f
    if wire > 100:
        return None
    return State(100-wire, bool(b[8] & 0x80), bool(b[7] & 1), b[9] & 15, bool(b[7] & 2))

SPEEDS = {"default": 0xFF, "standard": 0, "quietdrift": 1, "silent": 2}
ROLES = {"master": 1, "secondary": 2, "both": 3}

def position_frame(position: int, *, paired: bool = False, role: str | None = None,
                   speed: str = "default") -> bytes:
    if type(position) is not int or not 0 <= position <= 100:
        raise ValueError("Position must be an integer from 0 to 100")
    role = role or ("both" if paired else "master")
    if role not in ROLES or (not paired and role != "master") or speed not in SPEEDS:
        raise ValueError("Unsupported role or speed")
    wire, speed_byte = 100-position, SPEEDS[speed]
    fields = bytes((speed_byte, wire))
    if role == "both":
        fields += bytes((speed_byte, wire))
    return bytes.fromhex("570f450104") + bytes((ROLES[role],)) + fields

STOP = bytes.fromhex("570f45010001")
GROUP_STOP = bytes.fromhex("570f45010003")
CHAIN = bytes.fromhex("570f46020001")
def stop_frame(*, paired=False, role=None):
    role=role or ("both" if paired else "master")
    if role not in ROLES or (not paired and role!="master"):
        raise ValueError("Unsupported role")
    return bytes.fromhex("570f450100") + bytes((ROLES[role],))

HOME = bytes.fromhex("570f460403")
ADVANCED = bytes.fromhex("570f460402")
STATUS = bytes.fromhex("570f468101")

def read_pair_addresses(reply: bytes, master_address: str) -> str:
    """Read the partner slot documented for the master role (byte 1 == 2).

    The first MAC slot is documented as the master address when queried via
    the secondary, not as a guaranteed echo on the master. It is not
    used for identity on master replies. A reversed echo proves byte
    order for both addresses; otherwise use the documented byte order.
    The config flow additionally confirms the exact partner advertisement.
    """
    if len(reply) != 14 or reply[0] not in OK or reply[1] != 2:
        raise OperationError("Unrecognized two-motor chain")
    master = bytes.fromhex(master_address.replace(":", ""))
    first, slave = reply[2:8], reply[8:14]
    if first == master[::-1] and first != master:
        slave = slave[::-1]
    if slave in (master, master[::-1], bytes(6), bytes([255])*6):
        raise OperationError("Invalid secondary motor address")
    return ":".join(f"{n:02X}" for n in slave)


def chain_shape(reply: bytes, master_address: str) -> str:
    """Only structural facts, never MAC addresses or decrypted data."""
    if len(reply) != 14:
        return "unexpected_length"
    master = bytes.fromhex(master_address.replace(":", ""))
    first, second = reply[2:8], reply[8:14]
    first_kind = ("master" if first == master else "master_reversed" if first == master[::-1]
                  else "empty" if first in (bytes(6), bytes([255])*6) else "other")
    second_kind = ("empty" if second in (bytes(6), bytes([255])*6) else "self"
                   if second in (master, master[::-1]) else "distinct")
    return f"role={reply[1]},first={first_kind},second={second_kind}"

class CurtainDriver:
    def __init__(self, ble_device, key_id: str, encryption_key: str):
        self._key_id, self._key = check_key(key_id, encryption_key)
        self._conn = Connection(ble_device)
        self._session = None
        self._generation = -1
        self._operation = asyncio.Lock()
        self.diagnostic_stage = "idle"
        self.diagnostic_reply = "none"

    def update_ble_device(self, ble_device):
        self._conn.ble_device = ble_device

    async def close_connection(self):
        async with self._operation:
            await self._conn.disconnect()
            self._session = None

    async def _request_locked(self, payload):
        """One exchange; no automatic movement retry after ambiguous timeout."""
        try:
            async with self._conn.lock:
                self.diagnostic_stage = "gatt_connect"
                self.diagnostic_reply = "none"
                await self._conn.ensure_connected()
                if self._session is None or self._generation != self._conn.generation:
                    self.diagnostic_stage = "session_handshake"
                    reply = await self._conn.exchange(SESSION_REQUEST + bytes((self._key_id,)))
                    self.diagnostic_reply = self._reply_shape(reply)
                    self._session = Session.from_reply(self._key, reply)
                    self._generation = self._conn.generation
                self.diagnostic_stage = {HOME: "home_status", ADVANCED: "advanced_status", STATUS: "position_status", CHAIN: "paired_chain"}.get(payload, "command")
                self.diagnostic_reply = "none"
                header, cipher = self._session.encrypt(payload[1:])
                raw = await self._conn.exchange(bytes((payload[0], self._key_id)) + header + cipher)
                self.diagnostic_reply = self._reply_shape(raw)
                if not raw:
                    raise OperationError("No reply from Curtain 4")
                plain = raw[:1] + self._session.decrypt(raw[4:])
                self._session.advance()
                self.diagnostic_reply = self._reply_shape(plain)
                return plain
        except BaseException:
            self._session = None
            # Close only after leaving the Connection lock.
            try:
                await self._conn.disconnect()
            except Exception:
                pass
            raise

    @staticmethod
    def _reply_shape(reply: bytes) -> str:
        # Never log payload, keys, IVs, account IDs or MAC addresses.
        return f"status=0x{reply[0]:02x},length={len(reply)}" if reply else "empty"

    async def verify_key(self) -> None:
        """Read only: validate an encrypted status response, not a motion."""
        async with self._operation:
            reply = await self._request_locked(HOME)
            if ((len(reply) >= 12 and reply[0] in OK and reply[8] <= 100)
                or (len(reply) >= 11 and reply[0] == 0x81 and reply[10] <= 100)):
                return
            a = await self._request_locked(ADVANCED)
            s = await self._request_locked(STATUS)
            if len(a) < 5 or a[0] not in OK or a[3] in (0,255) or len(s) < 7 or s[0] not in OK or (s[4] & 127) > 100:
                raise OperationError("Encrypted status not confirmed")

    async def read_pair(self, master_address):
        async with self._operation:
            reply = await self._request_locked(CHAIN)
            self.diagnostic_reply += "," + chain_shape(reply, master_address)
            return read_pair_addresses(reply, master_address)

    async def send_position(self, position, *, master_address=None, slave_address=None, role=None, speed="default"):
        async with self._operation:
            if slave_address is not None:
                # A changed or removed link must not send a movement command.
                if master_address is None or read_pair_addresses(
                    await self._request_locked(CHAIN),master_address
                ).upper() != slave_address.upper():
                    raise OperationError("Two-motor chain changed; verify in official app")
            await self._command(position_frame(position, paired=slave_address is not None, role=role, speed=speed))

    async def stop(self, *, paired=False, role=None):
        async with self._operation:
            # Stop is deliberately one frame and does not wait for a read;
            # only the already verified configured master is used by the cover.
            await self._command(stop_frame(paired=paired,role=role))

    async def _command(self, payload):
        result = await self._request_locked(payload)
        if result[0] not in OK:
            raise OperationError("Curtain 4 rejected command")
