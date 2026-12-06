"""High-speed BLF preprocessing engine with multi-channel, CAN FD, OBD-II, and J1939 support."""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Optional

import can
import numpy as np
import pandas as pd

try:
    import cantools
except ImportError:
    cantools = None


OBD2_STANDARD_IDS = {0x7DF, 0x7E8, 0x7E9, 0x7EA, 0x7EB, 0x7EC, 0x7ED, 0x7EE, 0x7EF}

def _u8_valid(d: np.ndarray, idx: int, scale: float = 1.0, offset: float = 0.0) -> np.ndarray:
    raw = d[:, idx].astype(np.float64)
    out = raw * scale + offset
    out[d[:, idx] >= 0xFE] = np.nan
    return out


def _u16_valid(d: np.ndarray, lo: int, hi: int, scale: float = 1.0, offset: float = 0.0) -> np.ndarray:
    raw = (d[:, hi].astype(np.uint32) << 8) | d[:, lo].astype(np.uint32)
    out = raw.astype(np.float64) * scale + offset
    out[raw >= 0xFE00] = np.nan
    return out


def _u32_valid(d: np.ndarray, b0: int, scale: float = 1.0, offset: float = 0.0) -> np.ndarray:
    raw = (
        d[:, b0].astype(np.uint64)
        | (d[:, b0 + 1].astype(np.uint64) << 8)
        | (d[:, b0 + 2].astype(np.uint64) << 16)
        | (d[:, b0 + 3].astype(np.uint64) << 24)
    )
    out = raw.astype(np.float64) * scale + offset
    out[raw >= 0xFE000000] = np.nan
    return out


# PGN -> list of (signal_name, unit, min_bytes, decoder_fn)
J1939_DECODERS: dict[int, list[tuple[str, str, int, Callable[[np.ndarray], np.ndarray]]]] = {
    61440: [
        ("ERC1_ActualRetarderTorque", "%", 2, lambda d: _u8_valid(d, 1, 1.0, -125.0)),
    ],
    61441: [
        ("EBC1_BrakePedalPos", "%", 2, lambda d: _u8_valid(d, 1, 0.4, 0.0)),
    ],
    61443: [
        ("EEC2_AccelPedalPos1", "%", 2, lambda d: _u8_valid(d, 1, 0.4, 0.0)),
        ("EEC2_EnginePercentLoad", "%", 3, lambda d: _u8_valid(d, 2, 1.0, 0.0)),
    ],
    61444: [
        ("EEC1_DriverDemandTorque", "%", 2, lambda d: _u8_valid(d, 1, 1.0, -125.0)),
        ("EEC1_ActualEngineTorque", "%", 3, lambda d: _u8_valid(d, 2, 1.0, -125.0)),
        ("EEC1_EngineSpeed", "rpm", 5, lambda d: _u16_valid(d, 3, 4, 0.125, 0.0)),
    ],
    65110: [
        ("AT1T1I_DEFTankLevel", "%", 1, lambda d: _u8_valid(d, 0, 0.4, 0.0)),
        ("AT1T1I_DEFTankTemp", "degC", 2, lambda d: _u8_valid(d, 1, 1.0, -40.0)),
    ],
    65132: [
        ("TCO1_TachographSpeed", "km/h", 8, lambda d: _u16_valid(d, 6, 7, 1.0 / 256.0, 0.0)),
    ],
    65198: [
        ("AIR1_BrakeAirPressure1", "kPa", 3, lambda d: _u8_valid(d, 2, 8.0, 0.0)),
        ("AIR1_BrakeAirPressure2", "kPa", 4, lambda d: _u8_valid(d, 3, 8.0, 0.0)),
    ],
    65215: [
        ("EBC2_FrontAxleSpeed", "km/h", 2, lambda d: _u16_valid(d, 0, 1, 1.0 / 256.0, 0.0)),
    ],
    65217: [
        ("VDHR_TotalVehicleDistance", "km", 4, lambda d: _u32_valid(d, 0, 0.005, 0.0)),
    ],
    65247: [
        ("EEC3_NominalFrictionTorque", "%", 1, lambda d: _u8_valid(d, 0, 1.0, -125.0)),
    ],
    65253: [
        ("HOURS_TotalEngineHours", "hr", 4, lambda d: _u32_valid(d, 0, 0.05, 0.0)),
    ],
    65257: [
        ("LFC1_TotalFuelUsed", "L", 8, lambda d: _u32_valid(d, 4, 0.5, 0.0)),
    ],
    65262: [
        ("ET1_EngineCoolantTemp", "degC", 1, lambda d: _u8_valid(d, 0, 1.0, -40.0)),
        ("ET1_FuelTemp", "degC", 2, lambda d: _u8_valid(d, 1, 1.0, -40.0)),
        ("ET1_EngineOilTemp", "degC", 4, lambda d: _u16_valid(d, 2, 3, 0.03125, -273.0)),
    ],
    65263: [
        ("EFLP1_FuelDeliveryPressure", "kPa", 1, lambda d: _u8_valid(d, 0, 4.0, 0.0)),
        ("EFLP1_EngineOilPressure", "kPa", 4, lambda d: _u8_valid(d, 3, 4.0, 0.0)),
        ("EFLP1_CoolantLevel", "%", 8, lambda d: _u8_valid(d, 7, 0.4, 0.0)),
    ],
    65265: [
        ("CCVS1_ParkingBrakeSwitch", "state", 1, lambda d: np.where(((d[:, 0] >> 2) & 0x03) >= 2, np.nan, ((d[:, 0] >> 2) & 0x03).astype(np.float64))),
        ("CCVS1_WheelVehicleSpeed", "km/h", 3, lambda d: _u16_valid(d, 1, 2, 1.0 / 256.0, 0.0)),
        ("CCVS1_PTOGovernorState", "state", 7, lambda d: np.where((d[:, 6] & 0x1F) >= 30, np.nan, (d[:, 6] & 0x1F).astype(np.float64))),
    ],
    65266: [
        ("LFE1_EngineFuelRate", "L/h", 2, lambda d: _u16_valid(d, 0, 1, 0.05, 0.0)),
        ("LFE1_InstFuelEconomy", "km/L", 4, lambda d: _u16_valid(d, 2, 3, 1.0 / 512.0, 0.0)),
    ],
    65269: [
        ("AMB_BarometricPressure", "kPa", 1, lambda d: _u8_valid(d, 0, 0.5, 0.0)),
        ("AMB_AmbientAirTemp", "degC", 5, lambda d: _u16_valid(d, 3, 4, 0.03125, -273.0)),
        ("AMB_EngineAirIntakeTemp", "degC", 6, lambda d: _u8_valid(d, 5, 1.0, -40.0)),
    ],
    65270: [
        ("IC1_BoostPressure", "kPa", 2, lambda d: _u8_valid(d, 1, 2.0, 0.0)),
        ("IC1_IntakeManifoldTemp", "degC", 3, lambda d: _u8_valid(d, 2, 1.0, -40.0)),
    ],
    65271: [
        ("VEP1_AlternatorPotential", "V", 4, lambda d: _u16_valid(d, 2, 3, 0.05, 0.0)),
        ("VEP1_BatteryVoltage", "V", 6, lambda d: _u16_valid(d, 4, 5, 0.05, 0.0)),
    ],
}


@dataclass
class CanGroupData:
    """Compact NumPy container for one (channel, can_id) stream."""

    channel: int
    arb_id: int
    is_extended: bool
    is_fd: bool
    dlc: int
    protocol: str
    pgn: Optional[int]
    timestamps: np.ndarray  # float64, shape (N,)
    payloads: np.ndarray  # uint8, shape (N, dlc)

    @property
    def id_hex(self) -> str:
        return f"0x{self.arb_id:X}"

    @property
    def key_label(self) -> str:
        return f"CH{self.channel}:{self.id_hex}"


@dataclass
class BlfDataset:
    """In-memory preprocessed BLF dataset shared across all GUI tabs."""

    file_path: str
    total_frames: int
    duration_s: float
    channels: list[int]
    groups: dict[tuple[int, int], CanGroupData] = field(default_factory=dict)
    summary_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    standard_df: pd.DataFrame = field(default_factory=pd.DataFrame)


def parse_j1939_pgn(arb_id: int) -> int:
    """Extract 18-bit PGN from a 29-bit J1939 arbitration ID."""
    pf = (arb_id >> 16) & 0xFF
    ps = (arb_id >> 8) & 0xFF
    dp = (arb_id >> 24) & 0x03
    if pf < 240:
        return (dp << 16) | (pf << 8)
    return (dp << 16) | (pf << 8) | ps


def classify_byte_channel(values: np.ndarray) -> tuple[str, float]:
    """Classify a 1-D uint8 byte series as STATIC, COUNTER, CHECKSUM, or CANDIDATE."""
    n = values.shape[0]
    if n < 2:
        return "STATIC", 0.0

    uniq = int(np.unique(values).size)
    if uniq <= 1:
        return "STATIC", 0.0

    # Sample up to 20,000 transitions for fast bit-flip rate computation
    step = max(1, (n - 1) // 20000)
    v0 = values[:-1:step]
    v1 = values[1::step]
    xor_arr = np.bitwise_xor(v0, v1)
    # Count set bits using unpackbits
    flips = np.unpackbits(xor_arr[:, None], axis=1).sum(axis=1)
    flip_rate = float(flips.mean() / 8.0)

    # 8-bit rolling counter
    diff8 = (v1.astype(np.int16) - v0.astype(np.int16)) % 256
    if step == 1 and float(np.mean(diff8 == 1)) > 0.85:
        return "COUNTER", flip_rate

    # 4-bit low / high nibble rolling counter
    if step == 1:
        low_n = values & 0x0F
        if np.unique(low_n).size > 4:
            d_low = (low_n[1:].astype(np.int16) - low_n[:-1].astype(np.int16)) % 16
            if float(np.mean(d_low == 1)) > 0.85:
                return "COUNTER", flip_rate
        high_n = (values >> 4) & 0x0F
        if np.unique(high_n).size > 4:
            d_high = (high_n[1:].astype(np.int16) - high_n[:-1].astype(np.int16)) % 16
            if float(np.mean(d_high == 1)) > 0.85:
                return "COUNTER", flip_rate

    # Checksum / CRC heuristic
    if flip_rate > 0.40 and uniq > min(64, int(n * 0.45)):
        return "CHECKSUM", flip_rate

    return "CANDIDATE", flip_rate


def scan_blf_channels(blf_path: str, sample_limit: int = 50000) -> list[int]:
    """Quickly scan the first N frames of a BLF file to list available CAN channels."""
    channels = set()
    with can.BLFReader(blf_path) as reader:
        for idx, msg in enumerate(reader):
            channels.add(int(msg.channel))
            if idx >= sample_limit:
                break
    return sorted(channels)


def _decode_obd2_group(
    grp: CanGroupData,
    obd_db,
    max_rows: int = 5000,
) -> list[dict]:
    """Decode OBD-II response frames using cantools and OBD-v4.4.dbc if available."""
    if obd_db is None or grp.arb_id == 0x7DF:
        return []
    rows: list[dict] = []
    n = grp.timestamps.shape[0]
    stride = max(1, n // max_rows)
    try:
        msg_def = obd_db.get_message_by_frame_id(0x7E8)
    except Exception:
        return []

    for i in range(0, n, stride):
        raw_bytes = bytes(grp.payloads[i, :8])
        try:
            decoded = msg_def.decode(raw_bytes, decode_choices=False)
        except Exception:
            continue
        for sig_name, sig_val in decoded.items():
            if sig_name in ("S", "service", "response", "ParameterID_Service01"):
                continue
            if isinstance(sig_val, (int, float)):
                rows.append(
                    {
                        "time_s": round(float(grp.timestamps[i]), 4),
                        "channel": grp.channel,
                        "can_id": grp.id_hex,
                        "protocol": "OBD2",
                        "pgn": "",
                        "signal": sig_name,
                        "value": round(float(sig_val), 4),
                        "unit": "",
                    }
                )
    return rows


def load_and_preprocess_blf(
    blf_path: str,
    selected_channels: Optional[list[int]] = None,
    max_seconds: Optional[float] = None,
    obd_dbc_path: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> BlfDataset:
    """Load a Vector .blf file into compact NumPy arrays and build summary + standard tables."""
    if not os.path.isfile(blf_path):
        raise FileNotFoundError(f"BLF 파일을 찾을 수 없습니다: {blf_path}")

    allowed_ch = set(selected_channels) if selected_channels else None

    if progress_cb:
        progress_cb(5, "BLF 파일 스트림 열기 및 프레임 수집 중...")

    ts_buckets: dict[tuple[int, int], list[float]] = defaultdict(list)
    data_buckets: dict[tuple[int, int], list[bytes]] = defaultdict(list)
    meta_buckets: dict[tuple[int, int], tuple[bool, bool, int]] = {}

    t0: Optional[float] = None
    last_t = 0.0
    total_frames = 0
    seen_channels: set[int] = set()

    with can.BLFReader(blf_path) as reader:
        for msg in reader:
            if t0 is None:
                t0 = msg.timestamp
            rel_t = msg.timestamp - t0
            if max_seconds is not None and rel_t > max_seconds:
                break

            ch = int(msg.channel)
            seen_channels.add(ch)
            if allowed_ch is not None and ch not in allowed_ch:
                continue

            arb_id = int(msg.arbitration_id)
            key = (ch, arb_id)
            raw = bytes(msg.data)
            dlc = len(raw)

            ts_buckets[key].append(rel_t)
            data_buckets[key].append(raw)

            if key not in meta_buckets:
                meta_buckets[key] = (bool(msg.is_extended_id), bool(getattr(msg, "is_fd", False)), dlc)
            else:
                ext_prev, fd_prev, dlc_prev = meta_buckets[key]
                if dlc > dlc_prev or getattr(msg, "is_fd", False):
                    meta_buckets[key] = (ext_prev, fd_prev or bool(getattr(msg, "is_fd", False)), max(dlc_prev, dlc))

            total_frames += 1
            last_t = rel_t
            if progress_cb and total_frames % 100000 == 0:
                pct = min(55, 5 + int(total_frames / 30000))
                progress_cb(pct, f"프레임 읽는 중... ({total_frames:,} frames)")

    if total_frames == 0:
        raise ValueError("선택한 조건에서 읽을 수 있는 CAN 프레임이 없습니다.")

    if progress_cb:
        progress_cb(60, f"총 {total_frames:,} 프레임 NumPy 변환 및 바이트 통계 계산 중...")

    obd_db = None
    if cantools is not None and obd_dbc_path and os.path.isfile(obd_dbc_path):
        try:
            obd_db = cantools.database.load_file(obd_dbc_path)
        except Exception:
            obd_db = None

    groups: dict[tuple[int, int], CanGroupData] = {}
    summary_rows: list[dict] = []
    standard_rows: list[dict] = []

    keys_list = sorted(ts_buckets.keys())
    total_keys = max(1, len(keys_list))

    for idx_k, key in enumerate(keys_list):
        ch, arb_id = key
        is_ext, is_fd, max_dlc = meta_buckets[key]
        ts_arr = np.asarray(ts_buckets[key], dtype=np.float64)
        n_frames = ts_arr.shape[0]

        # Build padded uint8 payload matrix (N, max_dlc)
        if max_dlc > 0:
            raw_list = data_buckets[key]
            # Fast path when all frames have identical DLC
            buf = bytearray(n_frames * max_dlc)
            for r_i, b_item in enumerate(raw_list):
                l_item = len(b_item)
                offset = r_i * max_dlc
                buf[offset : offset + l_item] = b_item
            payload_arr = np.frombuffer(buf, dtype=np.uint8).reshape((n_frames, max_dlc)).copy()
        else:
            payload_arr = np.zeros((n_frames, 0), dtype=np.uint8)

        # Free bucket memory immediately
        del ts_buckets[key]
        del data_buckets[key]

        protocol = "PROPRIETARY"
        pgn: Optional[int] = None
        if not is_ext and arb_id in OBD2_STANDARD_IDS:
            protocol = "OBD2"
        elif is_ext:
            pgn = parse_j1939_pgn(arb_id)
            if pgn in J1939_DECODERS:
                protocol = "J1939_KNOWN"

        grp = CanGroupData(
            channel=ch,
            arb_id=arb_id,
            is_extended=is_ext,
            is_fd=is_fd,
            dlc=max_dlc,
            protocol=protocol,
            pgn=pgn,
            timestamps=ts_arr,
            payloads=payload_arr,
        )
        groups[key] = grp

        # Standard signal decoding
        if protocol == "J1939_KNOWN" and pgn in J1939_DECODERS:
            stride = max(1, n_frames // 3000)
            for sig_name, unit, min_bytes, decoder in J1939_DECODERS[pgn]:
                if max_dlc < min_bytes:
                    continue
                vals = decoder(payload_arr)
                if np.all(np.isnan(vals)):
                    continue
                for i in range(0, n_frames, stride):
                    v = float(vals[i])
                    if not np.isnan(v):
                        standard_rows.append(
                            {
                                "time_s": round(float(ts_arr[i]), 4),
                                "channel": ch,
                                "can_id": grp.id_hex,
                                "protocol": "J1939",
                                "pgn": pgn,
                                "signal": sig_name,
                                "value": round(v, 4),
                                "unit": unit,
                            }
                        )
        elif protocol == "OBD2":
            standard_rows.extend(_decode_obd2_group(grp, obd_db))

        # Per-ID timing statistics
        if n_frames > 1:
            diffs = np.diff(ts_arr)
            pos_diffs = diffs[diffs > 0]
            period_ms = float(np.median(pos_diffs) * 1000.0) if pos_diffs.size > 0 else 0.0
        else:
            period_ms = 0.0

        # Per-byte classification
        for b_idx in range(max_dlc):
            col = payload_arr[:, b_idx]
            b_class, flip_rate = classify_byte_channel(col)
            summary_rows.append(
                {
                    "channel": ch,
                    "can_id": grp.id_hex,
                    "arb_id": arb_id,
                    "is_fd": is_fd,
                    "is_extended": is_ext,
                    "protocol": protocol,
                    "pgn": pgn if pgn is not None else "",
                    "frame_count": n_frames,
                    "period_ms": round(period_ms, 2),
                    "dlc": max_dlc,
                    "byte_idx": b_idx,
                    "unique_vals": int(np.unique(col).size),
                    "min_val": int(col.min()),
                    "max_val": int(col.max()),
                    "bit_flip_rate": round(flip_rate, 4),
                    "byte_class": b_class,
                }
            )

        if progress_cb and (idx_k % 10 == 0 or idx_k == total_keys - 1):
            pct = 60 + int(38 * (idx_k + 1) / total_keys)
            progress_cb(pct, f"ID 통계 분석 중... ({idx_k + 1}/{total_keys})")

    summary_df = pd.DataFrame(summary_rows)
    standard_df = pd.DataFrame(standard_rows)

    if progress_cb:
        progress_cb(100, f"전처리 완료: {total_frames:,} 프레임, {len(groups)}개 채널·ID")

    return BlfDataset(
        file_path=blf_path,
        total_frames=total_frames,
        duration_s=round(last_t, 3),
        channels=sorted(seen_channels),
        groups=groups,
        summary_df=summary_df,
        standard_df=standard_df,
    )
