"""ISO 15765-2 (ISO-TP) state machine and ISO 15765-4 diagnostic addressing.

Pure protocol logic with no engine dependencies, so both the trace engine
(service-aware filtering) and the protocol engine (UDS transcripts, session
indexing) can share one implementation.
"""
from __future__ import annotations

import can

# ---- ISO 15765-4 "normal fixed" 29-bit diagnostic addressing --------------
# Physical  : 0x18DA<target><source>
# Functional: 0x18DB<0x33><source>
PHYSICAL_PREFIX = 0x18DA
FUNCTIONAL_PREFIX = 0x18DB
DEFAULT_TESTER_ADDRESS = 0xF1
FUNCTIONAL_TARGET_ADDRESS = 0x33

# ISO 15765-4 11-bit standard addressing
STANDARD_FUNCTIONAL_REQUEST_ID = 0x7DF
STANDARD_REQUEST_ID_RANGE = range(0x7E0, 0x7E8)
STANDARD_RESPONSE_ID_RANGE = range(0x7E8, 0x7F0)


def decode_fixed_addressing(arbitration_id: int) -> tuple[str, int, int] | None:
    """Decode a 29-bit diagnostic ID into (kind, target, source), or None."""
    prefix = arbitration_id >> 16
    if prefix == PHYSICAL_PREFIX:
        return "physical", (arbitration_id >> 8) & 0xFF, arbitration_id & 0xFF
    if prefix == FUNCTIONAL_PREFIX:
        return "functional", (arbitration_id >> 8) & 0xFF, arbitration_id & 0xFF
    return None


def physical_request_id(ecu_address: int, tester_address: int = DEFAULT_TESTER_ADDRESS) -> int:
    """Tester -> ECU: target is the ECU, source is the tester."""
    return (PHYSICAL_PREFIX << 16) | ((ecu_address & 0xFF) << 8) | (tester_address & 0xFF)


def physical_response_id(ecu_address: int, tester_address: int = DEFAULT_TESTER_ADDRESS) -> int:
    """ECU -> tester: target is the tester, source is the ECU."""
    return (PHYSICAL_PREFIX << 16) | ((tester_address & 0xFF) << 8) | (ecu_address & 0xFF)


# ---- ISO-TP reassembly ----------------------------------------------------

EVENT_COMPLETE = "COMPLETE"
EVENT_FIRST_FRAME = "FIRST_FRAME"
EVENT_CONSECUTIVE_FRAME = "CONSECUTIVE_FRAME"
EVENT_FLOW_CONTROL = "FLOW_CONTROL"
EVENT_SEQUENCE_ERROR = "ISOTP_SEQUENCE_ERROR"
EVENT_UNEXPECTED_CF = "UNEXPECTED_CONSECUTIVE_FRAME"
EVENT_UNKNOWN_PCI = "UNKNOWN_PCI"

ANOMALY_EVENTS = frozenset({EVENT_SEQUENCE_ERROR, EVENT_UNEXPECTED_CF, EVENT_UNKNOWN_PCI})


class IsoTpSession:
    """Per-arbitration-ID ISO-TP reassembly state (SF/FF/FC/CF), for both
    8-byte classical CAN and up to 64-byte CAN FD payloads.

    `feed()` returns one event dict per frame. `in_progress_sid` exposes the
    service identifier of the message currently being assembled, so callers
    can make per-frame decisions (e.g. service-aware filtering) before the
    message has finished arriving.
    """

    def __init__(self, arbitration_id: int):
        self.arbitration_id = arbitration_id
        self.active = False
        self.buffer = bytearray()
        self.expected_length = 0
        self.expected_sn = 1
        self.start_timestamp: float | None = None
        self.in_progress_sid: int | None = None

    def _reset(self) -> None:
        self.active = False
        self.buffer = bytearray()
        self.expected_length = 0
        self.expected_sn = 1
        self.start_timestamp = None
        self.in_progress_sid = None

    def feed(self, msg: can.Message) -> dict | None:
        data = msg.data
        if not data:
            return None
        pci_type = data[0] >> 4

        if pci_type == 0x0:  # Single Frame
            length = data[0] & 0x0F
            if length == 0 and len(data) > 1:  # CAN FD SF escape sequence
                length = data[1]
                payload = bytes(data[2:2 + length])
            else:
                payload = bytes(data[1:1 + length])
            self._reset()
            return {
                "event": EVENT_COMPLETE, "payload": payload, "timestamp": msg.timestamp,
                "sid": payload[0] if payload else None, "frame_type": "SF",
            }

        if pci_type == 0x1:  # First Frame
            length = ((data[0] & 0x0F) << 8) | data[1]
            offset = 2
            if length == 0 and len(data) >= 6:  # CAN FD FF escape (32-bit length)
                length = int.from_bytes(data[2:6], "big")
                offset = 6
            self.buffer = bytearray(data[offset:])
            self.expected_length = length
            self.expected_sn = 1
            self.active = True
            self.start_timestamp = msg.timestamp
            self.in_progress_sid = self.buffer[0] if self.buffer else None
            return {
                "event": EVENT_FIRST_FRAME, "timestamp": msg.timestamp,
                "total_length": length, "sid": self.in_progress_sid,
            }

        if pci_type == 0x2:  # Consecutive Frame
            sn = data[0] & 0x0F
            if not self.active:
                return {"event": EVENT_UNEXPECTED_CF, "timestamp": msg.timestamp}
            if sn != self.expected_sn:
                error = {
                    "event": EVENT_SEQUENCE_ERROR, "timestamp": msg.timestamp,
                    "expected_sn": self.expected_sn, "got_sn": sn,
                }
                self._reset()
                return error
            self.buffer.extend(data[1:])
            self.expected_sn = (self.expected_sn + 1) % 16
            if len(self.buffer) >= self.expected_length:
                payload = bytes(self.buffer[:self.expected_length])
                start_ts = self.start_timestamp
                self._reset()
                return {
                    "event": EVENT_COMPLETE, "payload": payload, "timestamp": msg.timestamp,
                    "start_timestamp": start_ts, "sid": payload[0] if payload else None,
                    "frame_type": "FF/CF",
                }
            return {"event": EVENT_CONSECUTIVE_FRAME, "timestamp": msg.timestamp, "sn": sn,
                    "sid": self.in_progress_sid}

        if pci_type == 0x3:  # Flow Control
            return {
                "event": EVENT_FLOW_CONTROL, "timestamp": msg.timestamp,
                "flow_status": data[0] & 0x0F,
                "block_size": data[1] if len(data) > 1 else 0,
                "st_min": data[2] if len(data) > 2 else 0,
            }

        return {"event": EVENT_UNKNOWN_PCI, "timestamp": msg.timestamp}
