"""Stage 5: transport protocol reassembly & UDS diagnostic session analyzer.

extract_uds_diagnostic_transcript, reassemble_j1939_multipacket,
discover_diagnostic_addressing, index_diagnostic_sessions,
export_transferred_data.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import can

from can_mcp.config import MAX_RESPONSE_CHARS, resolve_workspace_path
from can_mcp.engines.dbc_engine import _parse_int_literal
from can_mcp.engines.trace_engine import _resolve_trace_path, filter_and_export_trace, iter_trace_messages
from can_mcp.models.errors import CanMcpError
from can_mcp.utils import guardrail, isotp, transactions
from can_mcp.utils.isotp import IsoTpSession

# ---- ISO 14229 (UDS) service & negative-response-code tables --------------

UDS_SERVICES = {
    0x10: "DiagnosticSessionControl",
    0x11: "ECUReset",
    0x14: "ClearDiagnosticInformation",
    0x19: "ReadDTCInformation",
    0x22: "ReadDataByIdentifier",
    0x27: "SecurityAccess",
    0x2E: "WriteDataByIdentifier",
    0x31: "RoutineControl",
    0x34: "RequestDownload",
    0x36: "TransferData",
    0x37: "RequestTransferExit",
    0x3E: "TesterPresent",
    0x85: "ControlDTCSetting",
}

NRC_NAMES = {
    0x10: "GeneralReject",
    0x11: "ServiceNotSupported",
    0x12: "SubFunctionNotSupported",
    0x13: "IncorrectMessageLengthOrInvalidFormat",
    0x14: "ResponseTooLong",
    0x21: "BusyRepeatRequest",
    0x22: "ConditionsNotCorrect",
    0x24: "RequestSequenceError",
    0x31: "RequestOutOfRange",
    0x33: "SecurityAccessDenied",
    0x35: "InvalidKey",
    0x36: "ExceededNumberOfAttempts",
    0x37: "RequiredTimeDelayNotExpired",
    0x70: "UploadDownloadNotAccepted",
    0x71: "TransferDataSuspended",
    0x72: "GeneralProgrammingFailure",
    0x73: "WrongBlockSequenceCounter",
    0x78: "RequestCorrectlyReceived-ResponsePending",
    0x7E: "SubFunctionNotSupportedInActiveSession",
    0x7F: "ServiceNotSupportedInActiveSession",
}

# Standard 11-bit addressing defaults (ISO 15765-4).
DEFAULT_PHYSICAL_REQUEST_IDS = {isotp.STANDARD_FUNCTIONAL_REQUEST_ID, *isotp.STANDARD_REQUEST_ID_RANGE}
DEFAULT_PHYSICAL_RESPONSE_IDS = set(isotp.STANDARD_RESPONSE_ID_RANGE)


def _parse_address(value: str, label: str) -> int:
    parsed = _parse_int_literal(str(value))
    if parsed is None:
        raise CanMcpError("INVALID_DIAGNOSTIC_ID", f"Could not parse {label} ('{value}').",
                           "Use a decimal integer or a '0x...' hex string.")
    return parsed


def _resolve_diagnostic_ids(
    request_id: str | None,
    response_id: str | None,
    ecu_address: str | None = None,
    tester_address: str | None = None,
) -> tuple[set[int], set[int]]:
    """Three ways to say which conversation to look at, in priority order:

    1. `ecu_address` (e.g. "0x31") -> derive the ISO 15765-4 normal-fixed
       physical pair 0x18DA<ecu><tester> / 0x18DA<tester><ecu>.
    2. explicit `request_id` + `response_id` (any addressing scheme).
    3. neither -> the standard 11-bit 0x7DF / 0x7E0-0x7EF defaults.
    """
    if ecu_address is not None:
        ecu = _parse_address(ecu_address, "ecu_address")
        tester = _parse_address(tester_address, "tester_address") if tester_address is not None \
            else isotp.DEFAULT_TESTER_ADDRESS
        return {isotp.physical_request_id(ecu, tester)}, {isotp.physical_response_id(ecu, tester)}

    if request_id is not None or response_id is not None:
        if request_id is None or response_id is None:
            raise CanMcpError(
                "INCOMPLETE_DIAGNOSTIC_IDS", "Both request_id and response_id must be given together.",
                "Pass both IDs, or pass ecu_address instead, or neither for the 0x7DF/0x7E0-0x7EF defaults.",
            )
        return {_parse_address(request_id, "request_id")}, {_parse_address(response_id, "response_id")}

    return set(DEFAULT_PHYSICAL_REQUEST_IDS), set(DEFAULT_PHYSICAL_RESPONSE_IDS)

# A reflash TransferData block is multiple KB; emitting its full hex (twice,
# in both `raw` and `data`) is what blew a 10-second sample up to 2.3M chars.
# Short messages (VIN reads, seed/key, NRCs) stay verbatim; anything longer is
# previewed, with the full bytes still available in the exported log file.
MAX_VERBATIM_PAYLOAD_BYTES = 64


def _hex_preview(data: bytes) -> str:
    text = data.hex().upper()
    if len(data) <= MAX_VERBATIM_PAYLOAD_BYTES:
        return text
    head = data[:MAX_VERBATIM_PAYLOAD_BYTES].hex().upper()
    return f"{head}...(+{len(data) - MAX_VERBATIM_PAYLOAD_BYTES} bytes)"


def _decode_uds_payload(payload: bytes, timestamp: float, direction: str) -> dict:
    base = {
        "timestamp": timestamp, "direction": direction,
        "raw": _hex_preview(payload), "length_bytes": len(payload),
    }
    if not payload:
        return {**base, "type": "EMPTY"}

    sid = payload[0]
    if sid == 0x7F and len(payload) >= 3:
        original_sid, nrc = payload[1], payload[2]
        return {
            **base, "type": "NEGATIVE_RESPONSE",
            "service": UDS_SERVICES.get(original_sid, hex(original_sid)), "service_id": hex(original_sid),
            "sub_function": hex(payload[3]) if len(payload) > 3 else None,
            "nrc": hex(nrc), "nrc_name": NRC_NAMES.get(nrc, "Unknown"),
        }
    if sid in UDS_SERVICES:
        return {
            **base, "type": "REQUEST",
            "service": UDS_SERVICES[sid], "service_id": hex(sid),
            "sub_function": hex(payload[1]) if len(payload) > 1 else None,
            "data": _hex_preview(payload[2:]) if len(payload) > 2 else "",
        }
    if (sid - 0x40) in UDS_SERVICES:
        base_sid = sid - 0x40
        return {
            **base, "type": "POSITIVE_RESPONSE",
            "service": UDS_SERVICES[base_sid], "service_id": hex(base_sid),
            "data": _hex_preview(payload[1:]),
        }
    return {**base, "type": "UNKNOWN", "service_id": hex(sid)}


def _detect_security_lockout(transcript: list[dict]) -> list[dict]:
    """Every SecurityAccess negative response is a failed attempt; the
    ordered list of these *is* the lockout sequence the gate asks for.
    """
    return [
        {"event": "SECURITY_ACCESS_FAILURE", "timestamp": entry["timestamp"], "nrc_name": entry["nrc_name"]}
        for entry in transcript
        if entry.get("type") == "NEGATIVE_RESPONSE" and entry.get("service") == "SecurityAccess"
    ]


# Routine ISO-TP flow (FF/CF/FC) is normal protocol noise, not a finding: a
# single firmware download emits ~1M consecutive frames, so logging one entry
# each made this tool unusable on real reflash traces. Only genuine protocol
# anomalies are itemized; normal flow is counted instead.
_ISOTP_ANOMALY_EVENTS = frozenset({"ISOTP_SEQUENCE_ERROR", "UNEXPECTED_CONSECUTIVE_FRAME", "UNKNOWN_PCI"})
MAX_ISOTP_ANOMALIES = 200


def extract_uds_diagnostic_transcript(
    log_path: str,
    request_id: str | None = None,
    response_id: str | None = None,
    export_filtered_log_path: str | None = None,
    max_chars: int = MAX_RESPONSE_CHARS,
    ecu_address: str | None = None,
    tester_address: str | None = None,
) -> dict:
    path = _resolve_trace_path(log_path)
    request_ids, response_ids = _resolve_diagnostic_ids(request_id, response_id, ecu_address, tester_address)
    diagnostic_ids = request_ids | response_ids

    sessions: dict[int, IsoTpSession] = {}
    transcript: list[dict] = []
    isotp_anomalies: list[dict] = []
    frame_counts: dict[str, int] = defaultdict(int)

    for msg in iter_trace_messages(path):
        if msg.is_error_frame or msg.arbitration_id not in diagnostic_ids:
            continue
        direction = "REQUEST" if msg.arbitration_id in request_ids else "RESPONSE"
        session = sessions.setdefault(msg.arbitration_id, IsoTpSession(msg.arbitration_id))
        result = session.feed(msg)
        if result is None:
            continue
        event = result["event"]
        frame_counts[event] += 1
        if event == "COMPLETE":
            transcript.append(_decode_uds_payload(result["payload"], result["timestamp"], direction))
        elif event in _ISOTP_ANOMALY_EVENTS and len(isotp_anomalies) < MAX_ISOTP_ANOMALIES:
            anomaly = {k: v for k, v in result.items() if k != "payload"}
            isotp_anomalies.append({**anomaly, "arbitration_id_hex": hex(msg.arbitration_id), "direction": direction})

    security_events = _detect_security_lockout(transcript)
    anomaly_total = sum(frame_counts[e] for e in _ISOTP_ANOMALY_EVENTS)

    exported_log_path = None
    if export_filtered_log_path:
        include_ids = [hex(i) for i in diagnostic_ids]
        filter_and_export_trace(log_path, export_filtered_log_path, include_ids=include_ids)
        exported_log_path = export_filtered_log_path

    def build(prefix_transcript: list) -> dict:
        return {
            "log_path": log_path,
            "request_ids": sorted(hex(i) for i in request_ids),
            "response_ids": sorted(hex(i) for i in response_ids),
            "message_count": len(transcript),
            "transcript": prefix_transcript,
            "isotp_frame_counts": dict(frame_counts),
            "isotp_anomaly_count": anomaly_total,
            "isotp_anomalies": isotp_anomalies,
            "security_lockout_detected": any(e["nrc_name"] == "ExceededNumberOfAttempts" for e in security_events),
            "security_events": security_events,
            "exported_log_path": exported_log_path,
        }

    return guardrail.fit_rows_to_char_budget(build, transcript, max_chars)


# ---- J1939-21 transport protocol (BAM / CMDT) reassembly -------------------

PGN_TP_CM = 0xEC
PGN_TP_DT = 0xEB
TP_CM_BAM_CONTROL_BYTE = 0x20
TP_CM_RTS_CONTROL_BYTE = 0x10


def reassemble_j1939_multipacket(log_path: str, max_chars: int = MAX_RESPONSE_CHARS) -> dict:
    path = _resolve_trace_path(log_path)
    sessions: dict[int, dict] = {}
    completed: list[dict] = []

    for msg in iter_trace_messages(path):
        if msg.is_error_frame or not msg.is_extended_id or not msg.data:
            continue
        pf = (msg.arbitration_id >> 16) & 0xFF
        source_address = msg.arbitration_id & 0xFF

        if pf == PGN_TP_CM and len(msg.data) >= 8:
            control = msg.data[0]
            if control in (TP_CM_BAM_CONTROL_BYTE, TP_CM_RTS_CONTROL_BYTE):
                total_size = int.from_bytes(msg.data[1:3], "little")
                total_packets = msg.data[3]
                pgn = int.from_bytes(msg.data[5:8], "little")
                sessions[source_address] = {
                    "mode": "BAM" if control == TP_CM_BAM_CONTROL_BYTE else "CMDT",
                    "total_size": total_size, "total_packets": total_packets, "pgn": pgn,
                    "buffer": bytearray(total_size), "received": set(), "start_timestamp": msg.timestamp,
                }
            continue

        if pf == PGN_TP_DT and len(msg.data) >= 2:
            session = sessions.get(source_address)
            if session is None:
                continue
            sn = msg.data[0]
            offset = (sn - 1) * 7
            chunk = msg.data[1:8]
            take = max(0, min(len(chunk), session["total_size"] - offset))
            if take > 0:
                session["buffer"][offset:offset + take] = chunk[:take]
            session["received"].add(sn)
            if len(session["received"]) >= session["total_packets"]:
                completed.append({
                    "source_address": source_address, "source_address_hex": hex(source_address),
                    "mode": session["mode"], "pgn": session["pgn"], "pgn_hex": hex(session["pgn"]),
                    "total_size": session["total_size"],
                    "payload_hex": _hex_preview(bytes(session["buffer"])),
                    "start_timestamp": session["start_timestamp"], "end_timestamp": msg.timestamp,
                    "packet_count": session["total_packets"],
                })
                del sessions[source_address]

    incomplete = [
        {
            "source_address_hex": hex(sa), "pgn_hex": hex(s["pgn"]),
            "received_packets": len(s["received"]), "expected_packets": s["total_packets"],
        }
        for sa, s in sessions.items()
    ]

    def build(prefix_messages: list) -> dict:
        return {
            "log_path": log_path,
            "message_count": len(completed),
            "reassembled_messages": prefix_messages,
            "incomplete_session_count": len(incomplete),
            "incomplete_sessions": incomplete[:50],
        }

    return guardrail.fit_rows_to_char_budget(build, completed, max_chars)


# --------------------------------------------------------------------------
# discover_diagnostic_addressing
# --------------------------------------------------------------------------

def discover_diagnostic_addressing(log_path: str, max_chars: int = MAX_RESPONSE_CHARS) -> dict:
    """Find the diagnostic conversations present in a trace without being
    told the IDs, so callers don't have to decode 0x18DA<target><source> by
    hand. Reports every tester<->ECU pair it can see, under both ISO 15765-4
    29-bit normal-fixed addressing and 11-bit standard addressing.
    """
    path = _resolve_trace_path(log_path)

    frame_counts: dict[int, int] = defaultdict(int)
    channels_by_id: dict[int, set] = defaultdict(set)
    for msg in iter_trace_messages(path):
        if msg.is_error_frame:
            continue
        frame_counts[msg.arbitration_id] += 1
        if msg.channel is not None:
            channels_by_id[msg.arbitration_id].add(str(msg.channel))

    # (ecu, tester) -> counts, built from whichever direction(s) are present.
    pairs: dict[tuple[int, int], dict] = {}
    functional_requests = []

    for arbitration_id, count in frame_counts.items():
        decoded = decode = isotp.decode_fixed_addressing(arbitration_id)
        if decoded is None:
            continue
        kind, target, source = decoded
        if kind == "functional":
            functional_requests.append({
                "arbitration_id_hex": hex(arbitration_id), "tester_address_hex": hex(source),
                "frame_count": count,
            })
            continue
        # Physical: a request has the tester as source, a response as target.
        # We cannot know which address is the tester a priori, so record both
        # interpretations and let the request/response pairing resolve it.
        for ecu, tester, direction in ((target, source, "request"), (source, target, "response")):
            entry = pairs.setdefault((ecu, tester), {"request_frames": 0, "response_frames": 0, "channels": set()})
            entry[f"{direction}_frames"] += count
            entry["channels"].update(channels_by_id[arbitration_id])

    # A real pair has traffic in both directions, or at least matches the
    # conventional tester address 0xF1.
    discovered = []
    for (ecu, tester), entry in pairs.items():
        both_directions = entry["request_frames"] > 0 and entry["response_frames"] > 0
        if not (both_directions and (tester == isotp.DEFAULT_TESTER_ADDRESS or ecu != isotp.DEFAULT_TESTER_ADDRESS)):
            continue
        if tester != isotp.DEFAULT_TESTER_ADDRESS and ecu == isotp.DEFAULT_TESTER_ADDRESS:
            continue  # mirror of a pair already recorded the right way round
        discovered.append({
            "addressing": "iso15765_4_normal_fixed_29bit",
            "ecu_address_hex": hex(ecu),
            "tester_address_hex": hex(tester),
            "request_id_hex": hex(isotp.physical_request_id(ecu, tester)),
            "response_id_hex": hex(isotp.physical_response_id(ecu, tester)),
            "request_frames": entry["request_frames"],
            "response_frames": entry["response_frames"],
            "channels": sorted(entry["channels"]),
        })

    # 11-bit standard addressing: 0x7E0+n paired with 0x7E8+n.
    for offset in range(8):
        req_id, resp_id = 0x7E0 + offset, 0x7E8 + offset
        if frame_counts.get(req_id) or frame_counts.get(resp_id):
            discovered.append({
                "addressing": "iso15765_4_standard_11bit",
                "ecu_address_hex": hex(offset),
                "tester_address_hex": None,
                "request_id_hex": hex(req_id),
                "response_id_hex": hex(resp_id),
                "request_frames": frame_counts.get(req_id, 0),
                "response_frames": frame_counts.get(resp_id, 0),
                "channels": sorted(channels_by_id[req_id] | channels_by_id[resp_id]),
            })

    discovered.sort(key=lambda d: -(d["request_frames"] + d["response_frames"]))

    def build(prefix: list) -> dict:
        return {
            "log_path": log_path,
            "pair_count": len(discovered),
            "diagnostic_pairs": prefix,
            "functional_request_ids": functional_requests[:20],
        }

    return guardrail.fit_rows_to_char_budget(build, discovered, max_chars)


# --------------------------------------------------------------------------
# index_diagnostic_sessions
# --------------------------------------------------------------------------

DEFAULT_SESSION_GAP_SECONDS = 5.0
#  0x78 "ResponsePending" is routine during a reflash (the ECU is busy
#  erasing/writing); counting it as a failure would flag every healthy
#  download, so it is tallied separately from real negative responses.
ROUTINE_PENDING_NRC = "RequestCorrectlyReceived-ResponsePending"
DOWNLOAD_SERVICES = frozenset({"RequestDownload", "TransferData", "RequestTransferExit"})
# A tester routinely probes optional DIDs and gets RequestOutOfRange /
# ConditionsNotCorrect back; that is discovery, not failure. Only a negative
# response on a service that actually gates the reflash makes it a failure —
# otherwise a clean 7MB download gets reported as FAILED because of an
# unrelated DID probe.
FLASH_GATING_SERVICES = DOWNLOAD_SERVICES | {"SecurityAccess"}


def _summarize_session(session: dict) -> dict:
    services = session["request_services"] or session["services"]
    negatives = [
        {"service": svc, "nrc_name": nrc, "count": count}
        for (svc, nrc), count in sorted(session["negatives"].items(), key=lambda kv: -kv[1])
    ]
    transfer_bytes = session["transfer_bytes"]
    transfer_blocks = session["transfer_blocks"]

    blocking_errors = [n for n in negatives if n["service"] in FLASH_GATING_SERVICES]
    routine_rejections = [n for n in negatives if n["service"] not in FLASH_GATING_SERVICES]

    download = None
    if transfer_blocks or "RequestDownload" in services:
        if blocking_errors:
            download_outcome = "FAILED"
        elif "RequestTransferExit" in services:
            download_outcome = "COMPLETED"
        else:
            download_outcome = "INCOMPLETE"
        download = {
            "blocks": transfer_blocks,
            "bytes": transfer_bytes,
            "block_size_bytes": session["max_block_bytes"] or None,
            "request_download_count": services.get("RequestDownload", 0),
            "transfer_exit_count": services.get("RequestTransferExit", 0),
            "outcome": download_outcome,
        }

    if blocking_errors:
        outcome = "FAILED"
    elif download is not None:
        outcome = download["outcome"]
    else:
        outcome = "COMPLETED"

    return {
        "ecu_address_hex": session["ecu_address_hex"],
        "request_id_hex": session["request_id_hex"],
        "response_id_hex": session["response_id_hex"],
        "start_timestamp": round(session["start"], 6),
        "end_timestamp": round(session["end"], 6),
        "start_offset_s": round(session["start_offset"], 6),
        "end_offset_s": round(session["end_offset"], 6),
        "duration_s": round(session["end"] - session["start"], 6),
        "started_by": session["started_by"],
        "message_count": session["message_count"],
        "request_services": dict(sorted(services.items(), key=lambda kv: -kv[1])),
        "download": download,
        "blocking_errors": blocking_errors,
        "routine_rejections": routine_rejections[:10],
        "pending_response_count": session["pending"],
        "outcome": outcome,
    }


def index_diagnostic_sessions(
    log_path: str,
    ecu_address: str | None = None,
    request_id: str | None = None,
    response_id: str | None = None,
    tester_address: str | None = None,
    session_gap_seconds: float = DEFAULT_SESSION_GAP_SECONDS,
    max_chars: int = MAX_RESPONSE_CHARS,
) -> dict:
    """Index the diagnostic sessions in a trace: who talked to which ECU,
    when, which UDS services were used, and how any software download went —
    without decoding payloads into the response.

    A session is cut at an idle gap longer than `session_gap_seconds`;
    `started_by` reports the service that opened it (typically TesterPresent
    or DiagnosticSessionControl), so periodic TesterPresent keep-alives
    inside an active session do not split it into fragments.
    """
    path = _resolve_trace_path(log_path)

    explicit = ecu_address is not None or request_id is not None or response_id is not None
    if explicit:
        request_ids, response_ids = _resolve_diagnostic_ids(request_id, response_id, ecu_address, tester_address)
        pair_list = [{
            "request_id": next(iter(request_ids)), "response_id": next(iter(response_ids)),
            "ecu_address_hex": ecu_address if ecu_address else "unknown",
        }]
    else:
        discovered = discover_diagnostic_addressing(log_path, max_chars=10**9)
        pair_list = [
            {"request_id": _parse_address(p["request_id_hex"], "request_id"),
             "response_id": _parse_address(p["response_id_hex"], "response_id"),
             "ecu_address_hex": p["ecu_address_hex"]}
            for p in discovered["diagnostic_pairs"]
        ]
        if not pair_list:
            return {
                "log_path": log_path, "session_count": 0, "sessions": [],
                "note": "No diagnostic conversations found. Pass ecu_address, or request_id+response_id.",
            }

    id_to_pair: dict[int, dict] = {}
    for pair in pair_list:
        id_to_pair[pair["request_id"]] = pair
        id_to_pair[pair["response_id"]] = pair

    isotp_sessions: dict[int, IsoTpSession] = {}
    open_sessions: dict[str, dict] = {}
    finished: list[dict] = []
    trace_start: float | None = None

    def close(key: str) -> None:
        if key in open_sessions:
            finished.append(_summarize_session(open_sessions.pop(key)))

    for msg in iter_trace_messages(path):
        if trace_start is None:
            trace_start = msg.timestamp
        if msg.is_error_frame or msg.arbitration_id not in id_to_pair:
            continue
        pair = id_to_pair[msg.arbitration_id]
        is_request = msg.arbitration_id == pair["request_id"]

        isotp_session = isotp_sessions.setdefault(msg.arbitration_id, IsoTpSession(msg.arbitration_id))
        result = isotp_session.feed(msg)
        if result is None or result["event"] != isotp.EVENT_COMPLETE:
            continue

        decoded = _decode_uds_payload(result["payload"], result["timestamp"], "REQUEST" if is_request else "RESPONSE")
        service = decoded.get("service")
        key = pair["ecu_address_hex"]
        current = open_sessions.get(key)

        if current is not None and msg.timestamp - current["end"] > session_gap_seconds:
            close(key)
            current = None
        if current is None:
            current = {
                "ecu_address_hex": key,
                "request_id_hex": hex(pair["request_id"]), "response_id_hex": hex(pair["response_id"]),
                "start": msg.timestamp, "end": msg.timestamp,
                "start_offset": msg.timestamp - trace_start, "end_offset": msg.timestamp - trace_start,
                "started_by": service or decoded["type"], "services": defaultdict(int),
                "request_services": defaultdict(int), "response_services": defaultdict(int),
                "negatives": defaultdict(int), "pending": 0, "message_count": 0,
                "transfer_blocks": 0, "transfer_bytes": 0, "max_block_bytes": 0,
            }
            open_sessions[key] = current

        current["end"] = msg.timestamp
        current["end_offset"] = msg.timestamp - trace_start
        current["message_count"] += 1
        if service:
            current["services"][service] += 1
            # Counting requests separately matters: "22 RequestDownload" is
            # ambiguous when each request and its positive response both tally.
            current["request_services" if is_request else "response_services"][service] += 1
        if decoded["type"] == "NEGATIVE_RESPONSE":
            if decoded["nrc_name"] == ROUTINE_PENDING_NRC:
                current["pending"] += 1
            else:
                current["negatives"][(service, decoded["nrc_name"])] += 1
        if is_request and service == "TransferData":
            # payload is [0x36, blockSequenceCounter, ...data]
            block_bytes = max(0, decoded["length_bytes"] - 2)
            current["transfer_blocks"] += 1
            current["transfer_bytes"] += block_bytes
            current["max_block_bytes"] = max(current["max_block_bytes"], block_bytes)

    for key in list(open_sessions):
        close(key)
    finished.sort(key=lambda s: s["start_timestamp"])

    def build(prefix: list) -> dict:
        return {
            "log_path": log_path,
            "trace_start_timestamp": trace_start,
            "session_count": len(finished),
            "sessions": prefix,
        }

    return guardrail.fit_rows_to_char_budget(build, finished, max_chars)


# --------------------------------------------------------------------------
# export_transferred_data
# --------------------------------------------------------------------------

def export_transferred_data(
    log_path: str,
    output_path: str,
    ecu_address: str | None = None,
    request_id: str | None = None,
    response_id: str | None = None,
    tester_address: str | None = None,
) -> dict:
    """Reassemble the bytes delivered by UDS TransferData (0x36) into a
    single binary file — the firmware/calibration image as the ECU received
    it, so it can be checksummed or compared against the source image.

    Each TransferData request carries [0x36, blockSequenceCounter, ...data];
    the two-byte header is stripped and the data concatenated in order. A
    break in the block sequence counter is reported rather than silently
    producing a corrupt image.
    """
    path = _resolve_trace_path(log_path)
    out_path = resolve_workspace_path(output_path)
    request_ids, _ = _resolve_diagnostic_ids(request_id, response_id, ecu_address, tester_address)

    isotp_sessions: dict[int, IsoTpSession] = {}
    chunks: list[bytes] = []
    expected_counter: int | None = None
    sequence_breaks: list[dict] = []
    segments: list[dict] = []
    block_count = 0
    first_ts = last_ts = None

    for msg in iter_trace_messages(path):
        if msg.is_error_frame or msg.arbitration_id not in request_ids:
            continue
        isotp_session = isotp_sessions.setdefault(msg.arbitration_id, IsoTpSession(msg.arbitration_id))
        result = isotp_session.feed(msg)
        if result is None or result["event"] != isotp.EVENT_COMPLETE:
            continue
        payload = result["payload"]
        if not payload:
            continue

        # Each RequestDownload (0x34) starts a new transfer whose block
        # sequence counter restarts, so segment boundaries are tracked rather
        # than mistaken for corruption in one contiguous image.
        if payload[0] == 0x34:
            segments.append({
                "segment_index": len(segments),
                "start_byte_offset": sum(len(c) for c in chunks),
                "start_timestamp": round(result["timestamp"], 6),
                "blocks": 0, "bytes": 0,
            })
            expected_counter = None
            continue

        if len(payload) < 2 or payload[0] != 0x36:
            continue

        counter = payload[1]
        # ISO 14229-1: blockSequenceCounter starts at 0x01 and wraps 0xFF->0x00.
        if expected_counter is not None and counter != expected_counter:
            sequence_breaks.append({
                "timestamp": round(result["timestamp"], 6),
                "expected_block_counter": expected_counter, "got_block_counter": counter,
            })
        expected_counter = (counter + 1) & 0xFF

        chunks.append(payload[2:])
        block_count += 1
        if segments:
            segments[-1]["blocks"] += 1
            segments[-1]["bytes"] += len(payload) - 2
        if first_ts is None:
            first_ts = result["timestamp"]
        last_ts = result["timestamp"]

    if block_count == 0:
        raise CanMcpError(
            "NO_TRANSFER_DATA_FOUND",
            f"No UDS TransferData (0x36) requests found on {sorted(hex(i) for i in request_ids)}.",
            "Check the ECU address/request ID, or run index_diagnostic_sessions to see which "
            "ECUs actually performed a download in this trace.",
        )

    image = b"".join(chunks)
    tmp_path = out_path.with_name(out_path.stem + ".tmp" + out_path.suffix)
    tmp_path.write_bytes(image)
    backup = transactions.commit_file_atomically(tmp_path, out_path)

    import hashlib
    return {
        "success": True,
        "log_path": log_path,
        "output_path": output_path,
        "backup_path": str(backup) if backup else None,
        "request_ids": sorted(hex(i) for i in request_ids),
        "block_count": block_count,
        "total_bytes": len(image),
        "sha256": hashlib.sha256(image).hexdigest(),
        "first_block_timestamp": round(first_ts, 6) if first_ts else None,
        "last_block_timestamp": round(last_ts, 6) if last_ts else None,
        "segment_count": len(segments),
        "segments": segments[:50],
        "sequence_break_count": len(sequence_breaks),
        "sequence_breaks": sequence_breaks[:20],
        "image_complete": not sequence_breaks,
        "note": (
            "Multiple RequestDownload segments were concatenated in transfer order; see `segments` "
            "for each one's byte offset. This is the byte stream the ECU received, not necessarily "
            "one contiguous memory image."
        ) if len(segments) > 1 else None,
    }
