"""Signal bit-field extraction, correlation search, and 20% holdout validation engine."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
import pandas as pd

from core.blf_engine import BlfDataset, CanGroupData


@dataclass
class CandidateResult:
    """Single candidate bit-field correlation result."""

    target: str
    channel: int
    can_id: str
    arb_id: int
    start_bit: int
    length_bits: int
    endian: str  # "intel" or "motorola"
    signed: bool
    r_train: float
    r_holdout: float
    rmse_holdout: float
    est_scale: float
    est_offset: float
    confidence: str  # "상", "중", "하"
    period_ms: float
    dlc: int
    is_extended: bool


def extract_bit_signal(
    payloads: np.ndarray,
    start_bit: int,
    length_bits: int,
    endian: str = "intel",
    signed: bool = False,
) -> np.ndarray:
    """Extract an arbitrary bit-field (1..32 bits) from uint8 payloads (N, dlc) using DBC bit numbering.

    - Intel (little-endian): start_bit is LSB index (byte * 8 + bit_in_byte).
    - Motorola (big-endian, DBC MSB convention): start_bit is MSB index; bits step
      downward within each byte (7..0), then continue at (byte + 1, bit 7).
    """
    n, dlc = payloads.shape
    if n == 0 or dlc == 0 or length_bits <= 0 or length_bits > 32:
        return np.zeros(n, dtype=np.float64)

    max_bit = dlc * 8

    if endian == "intel":
        if start_bit < 0 or start_bit + length_bits > max_bit:
            return np.zeros(n, dtype=np.float64)
        b_start = start_bit // 8
        b_end = (start_bit + length_bits - 1) // 8
        bit_shift = start_bit % 8

        raw = np.zeros(n, dtype=np.uint64)
        for idx, b in enumerate(range(b_start, b_end + 1)):
            raw |= payloads[:, b].astype(np.uint64) << (idx * 8)
        mask = (1 << length_bits) - 1
        raw = (raw >> bit_shift) & mask
    else:
        # Motorola DBC MSB convention
        if start_bit < 0 or start_bit >= max_bit:
            return np.zeros(n, dtype=np.float64)
        byte_idx = start_bit // 8
        bit_in_byte = start_bit % 8
        remaining = length_bits
        raw = np.zeros(n, dtype=np.uint64)

        while remaining > 0:
            if byte_idx >= dlc:
                return np.zeros(n, dtype=np.float64)
            avail = bit_in_byte + 1
            take = min(remaining, avail)
            shift_right = avail - take
            mask = (1 << take) - 1
            part = (payloads[:, byte_idx].astype(np.uint64) >> shift_right) & mask
            raw = (raw << take) | part
            remaining -= take
            byte_idx += 1
            bit_in_byte = 7

    raw_i64 = raw.astype(np.int64)
    if signed:
        sign_bit = 1 << (length_bits - 1)
        full_range = 1 << length_bits
        raw_i64 = np.where(raw_i64 >= sign_bit, raw_i64 - full_range, raw_i64)
    return raw_i64.astype(np.float64)


def build_reference_from_segments(
    segments: list[tuple[float, float, float]],
    dt: float = 0.1,
) -> pd.DataFrame:
    """Create a synthetic (time_s, value) reference curve from user-entered time intervals.

    Each tuple is (start_s, end_s, value). Adjacent segments are linearly connected at boundaries.
    """
    if not segments:
        raise ValueError("최소 1개 이상의 시간 구간을 입력해야 합니다.")

    ordered = sorted(segments, key=lambda x: x[0])
    times: list[float] = []
    values: list[float] = []

    for idx, (t_start, t_end, val) in enumerate(ordered):
        if t_end <= t_start:
            continue
        seg_t = np.arange(t_start, t_end, dt, dtype=np.float64)
        if seg_t.size == 0:
            seg_t = np.array([t_start], dtype=np.float64)

        # Smooth transition from previous segment if values differ
        if idx > 0 and len(values) > 0:
            prev_val = values[-1]
            ramp_len = min(seg_t.size, max(2, int(2.0 / dt)))
            seg_v = np.full(seg_t.size, val, dtype=np.float64)
            seg_v[:ramp_len] = np.linspace(prev_val, val, ramp_len)
        else:
            seg_v = np.full(seg_t.size, val, dtype=np.float64)

        times.extend(seg_t.tolist())
        values.extend(seg_v.tolist())

    if len(times) < 5:
        raise ValueError("유효한 기준 구간 포인트가 부족합니다. 시작/종료 시간을 확인하세요.")

    return pd.DataFrame({"time_s": times, "value": values})


def _grade_confidence(r_tr: float, r_va: float, rmse_va: float = 0.0, y_span: float = 1.0) -> str:
    abs_tr = abs(r_tr)
    abs_va = abs(r_va) if not np.isnan(r_va) else 0.0
    nrmse = rmse_va / max(1e-6, y_span)
    if abs_tr >= 0.92 and (abs_va >= 0.88 or nrmse <= 0.05):
        return "상"
    if abs_tr >= 0.80 and (abs_va >= 0.72 or nrmse <= 0.10):
        return "중"
    return "하"


def run_candidate_search(
    dataset: BlfDataset,
    ref_df: pd.DataFrame,
    target_name: str,
    include_aligned_8_16: bool = True,
    include_unaligned_10_14: bool = False,
    min_abs_r: float = 0.65,
    top_k: int = 30,
    channel_filter: Optional[list[int]] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> list[CandidateResult]:
    """Scan candidate bit-fields against a reference DataFrame (time_s, value)."""
    if "time_s" not in ref_df.columns or "value" not in ref_df.columns:
        raise ValueError("기준 데이터에는 'time_s'와 'value' 컬럼이 필요합니다.")

    ref_clean = ref_df.dropna(subset=["time_s", "value"]).sort_values("time_s")
    if len(ref_clean) < 10:
        raise ValueError("기준 데이터 행 수가 너무 적습니다(최소 10행 필요).")

    ref_t = ref_clean["time_s"].to_numpy(dtype=np.float64)
    ref_v = ref_clean["value"].to_numpy(dtype=np.float64)
    t_min, t_max = float(ref_t[0]), float(ref_t[-1])
    split_t = t_min + 0.8 * (t_max - t_min)

    summary = dataset.summary_df
    if summary.empty:
        return []

    cand_sub = summary[(summary["protocol"] == "PROPRIETARY") & (summary["byte_class"] == "CANDIDATE")]
    if channel_filter:
        cand_sub = cand_sub[cand_sub["channel"].isin(channel_filter)]

    grouped_bytes = (
        cand_sub.groupby(["channel", "arb_id"])["byte_idx"].apply(set).to_dict()
    )
    period_lookup = (
        cand_sub.groupby(["channel", "arb_id"])["period_ms"].first().to_dict()
    )

    keys = sorted(grouped_bytes.keys())
    total_keys = max(1, len(keys))
    results: list[CandidateResult] = []

    for idx_k, (ch, arb_id) in enumerate(keys):
        grp: Optional[CanGroupData] = dataset.groups.get((ch, arb_id))
        if grp is None or grp.timestamps.shape[0] < 20:
            continue

        # Overlap window with reference
        t_all = grp.timestamps
        in_win = (t_all >= t_min) & (t_all <= t_max)
        if int(in_win.sum()) < 20:
            continue

        # Downsample very dense streams (> 8,000 pts) for rapid correlation scanning
        idxs = np.flatnonzero(in_win)
        stride = max(1, idxs.size // 8000)
        idxs = idxs[::stride]

        t_can = t_all[idxs]
        pay_sub = grp.payloads[idxs]
        y_ref = np.interp(t_can, ref_t, ref_v)

        tr_mask = t_can <= split_t
        va_mask = t_can > split_t
        if int(tr_mask.sum()) < 10 or int(va_mask.sum()) < 5:
            continue

        y_tr = y_ref[tr_mask]
        y_va = y_ref[va_mask]
        std_y_tr = float(np.std(y_tr))
        std_y_va = float(np.std(y_va))
        if std_y_tr < 1e-9:
            continue

        cand_bytes = sorted(grouped_bytes[(ch, arb_id)])
        cand_set = set(cand_bytes)
        configs: list[tuple[int, int, str, bool]] = []

        for b_idx in cand_bytes:
            if include_aligned_8_16:
                configs.append((b_idx * 8, 8, "intel", False))
                configs.append((b_idx * 8, 8, "intel", True))
                if (b_idx + 1) in cand_set:
                    configs.append((b_idx * 8, 16, "intel", False))
                    configs.append((b_idx * 8, 16, "intel", True))
                    configs.append((b_idx * 8 + 7, 16, "motorola", False))
                    configs.append((b_idx * 8 + 7, 16, "motorola", True))

            if include_unaligned_10_14 and (b_idx + 1) in cand_set:
                for bits in (10, 12, 14):
                    configs.append((b_idx * 8, bits, "intel", False))
                    configs.append((b_idx * 8 + 4, bits, "intel", False))
                    configs.append((b_idx * 8 + 7, bits, "motorola", False))
                    configs.append((b_idx * 8 + 3, bits, "motorola", False))

        # Deduplicate configs
        seen_cfg = set()
        for start_bit, length_bits, endian, signed in configs:
            cfg_key = (start_bit, length_bits, endian, signed)
            if cfg_key in seen_cfg:
                continue
            seen_cfg.add(cfg_key)

            raw = extract_bit_signal(pay_sub, start_bit, length_bits, endian, signed)
            x_tr = raw[tr_mask]
            std_x_tr = float(np.std(x_tr))
            if std_x_tr < 1e-9:
                continue

            r_tr = float(np.corrcoef(x_tr, y_tr)[0, 1])
            if np.isnan(r_tr) or abs(r_tr) < min_abs_r:
                continue

            # Closed-form linear fit (faster than np.polyfit in tight loops)
            cov = float(np.mean((x_tr - x_tr.mean()) * (y_tr - y_tr.mean())))
            scale = cov / (std_x_tr * std_x_tr)
            offset = float(y_tr.mean() - scale * x_tr.mean())

            x_va = raw[va_mask]
            pred_va = x_va * scale + offset
            if std_y_va > 1e-9 and float(np.std(pred_va)) > 1e-9:
                r_va = float(np.corrcoef(pred_va, y_va)[0, 1])
            else:
                r_va = 0.0
            rmse_va = float(np.sqrt(np.mean((pred_va - y_va) ** 2)))

            results.append(
                CandidateResult(
                    target=target_name,
                    channel=ch,
                    can_id=grp.id_hex,
                    arb_id=arb_id,
                    start_bit=start_bit,
                    length_bits=length_bits,
                    endian=endian,
                    signed=signed,
                    r_train=round(r_tr, 4),
                    r_holdout=round(r_va, 4),
                    rmse_holdout=round(rmse_va, 4),
                    est_scale=round(scale, 6),
                    est_offset=round(offset, 4),
                    confidence=_grade_confidence(r_tr, r_va, rmse_va, float(np.ptp(ref_v))),
                    period_ms=float(period_lookup.get((ch, arb_id), 0.0)),
                    dlc=grp.dlc,
                    is_extended=grp.is_extended,
                )
            )

        if progress_cb and (idx_k % 5 == 0 or idx_k == total_keys - 1):
            pct = int(100 * (idx_k + 1) / total_keys)
            progress_cb(pct, f"후보 탐색 중... ({idx_k + 1}/{total_keys} ID)")

    # Sort by absolute holdout correlation, then absolute train correlation, then lower RMSE
    results.sort(key=lambda c: (abs(c.r_holdout), abs(c.r_train), -c.rmse_holdout), reverse=True)
    return results[:top_k]


def evaluate_signal_diagnostics(
    timestamps: np.ndarray,
    values: np.ndarray,
    target_name: str = "",
) -> list[str]:
    """Return human-readable physical plausibility warnings for a decoded signal."""
    warnings: list[str] = []
    if values.size < 10:
        return ["데이터 포인트가 부족합니다."]

    vmin = float(np.nanmin(values))
    vmax = float(np.nanmax(values))
    vspan = vmax - vmin

    name_lower = target_name.lower()
    if any(k in name_lower for k in ("speed", "차속", "rpm", "soc")) and vmin < -0.5:
        warnings.append(f"음수 값 감지 (최소 {vmin:.2f}) — 부호(Signed) 또는 Offset 확인 필요")

    if vspan > 1e-6:
        diffs = np.abs(np.diff(values))
        p99 = float(np.percentile(diffs, 99))
        med = float(np.median(diffs))
        if p99 > 0.25 * vspan and p99 > max(med * 20.0, 1e-6):
            warnings.append("급격한 스파이크/톱니파 의심 — Intel/Motorola 엔디안 전환을 확인하세요")

        # Flat clipping check
        at_max_ratio = float(np.mean(np.isclose(values, vmax, atol=1e-6)))
        if at_max_ratio > 0.35 and vspan > 1.0:
            warnings.append(f"최댓값({vmax:.2f}) 포화 구간이 {at_max_ratio * 100:.0f}% 이상입니다")

    if not warnings:
        warnings.append("물리적 이상 징후 없음 (정상 범위)")
    return warnings
