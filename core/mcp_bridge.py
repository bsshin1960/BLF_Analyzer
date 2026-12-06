"""Bridge to canbus-mcp engines with automatic portable fallback for standalone .exe distribution."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Optional

import can
import cantools
import numpy as np

from core.blf_engine import BlfDataset, parse_j1939_pgn


@dataclass
class McpAnalysisReport:
    """Structured result from MCP analysis (multipacket, bus health, unknown-frame reverse engineering)."""

    engine_source: str  # "canbus-mcp (실제 MCP 엔진)" or "내장 MCP 호환 엔진 (오프라인)"
    multipacket_count: int = 0
    multipacket_rows: list[dict] = field(default_factory=list)
    bus_health_summary: str = ""
    bus_health_rows: list[dict] = field(default_factory=list)
    unknown_frame_rows: list[dict] = field(default_factory=list)


def _find_canbus_mcp_python() -> Optional[str]:
    """Locate the installed canbus-mcp virtual environment python.exe if present."""
    base_dirs = [
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.getcwd(),
        os.getcwd(),
    ]
    for base in base_dirs:
        cand = os.path.join(base, "mcp_servers", "canbus-mcp-main", ".venv", "Scripts", "python.exe")
        if os.path.isfile(cand):
            return cand
        cand2 = os.path.join(os.path.dirname(base), "mcp_servers", "canbus-mcp-main", ".venv", "Scripts", "python.exe")
        if os.path.isfile(cand2):
            return cand2
    return None


def _run_external_canbus_mcp(py_exe: str, snippet: str, timeout_s: int = 120) -> Optional[dict]:
    """Run a JSON-returning query against the installed canbus-mcp server modules."""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [py_exe, "-c", snippet],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            # Parse last JSON line
            for line in reversed(proc.stdout.strip().splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    return json.loads(line)
    except Exception:
        return None
    return None


def run_mcp_blf_analysis(
    blf_path: str,
    dataset: Optional[BlfDataset] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> McpAnalysisReport:
    """Run MCP-level analysis: J1939 multipacket reassembly, bus health, and entropy reverse engineering."""
    if progress_cb:
        progress_cb(10, "MCP 정밀 엔진(canbus-mcp) 연결 확인 중...")

    mcp_py = _find_canbus_mcp_python()
    if mcp_py:
        if progress_cb:
            progress_cb(25, "canbus-mcp 엔진으로 J1939 멀티패킷 · 버스건전성 · 엔트로피 분석 중...")
        snippet = (
            "import json; from can_mcp import server\n"
            f"p = {blf_path!r}\n"
            "mp = server.reassemble_j1939_multipacket(p)\n"
            "bh = server.analyze_bus_health_and_faults(p)\n"
            "re_res = server.reverse_engineer_unknown_frames(p)\n"
            "print(json.dumps({'mp': mp, 'bh': bh, 're': re_res}, default=str, ensure_ascii=False))\n"
        )
        raw = _run_external_canbus_mcp(mcp_py, snippet, timeout_s=120)
        if raw:
            if progress_cb:
                progress_cb(90, "canbus-mcp 결과 정리 중...")
            return _parse_external_report(raw)

    # Portable offline fallback (works in standalone .exe on any PC!)
    if progress_cb:
        progress_cb(30, "내장 MCP 호환 엔진으로 멀티패킷 · 버스건전성 · 엔트로피 분석 중...")
    return _run_portable_mcp_fallback(blf_path, dataset, progress_cb)


def _parse_external_report(raw: dict) -> McpAnalysisReport:
    mp = raw.get("mp", {}) or {}
    bh = raw.get("bh", {}) or {}
    re_res = raw.get("re", {}) or {}

    mp_msgs = mp.get("reassembled_messages", []) or []
    mp_rows = []
    for m in mp_msgs[:100]:
        mp_rows.append(
            {
                "channel": m.get("channel", "-"),
                "pgn": m.get("pgn", m.get("target_pgn", "-")),
                "src": m.get("source_address", m.get("src", "-")),
                "length": m.get("total_bytes", m.get("length", "-")),
                "payload_hex": str(m.get("payload_hex", m.get("data_hex", "")))[:64],
                "note": str(m.get("transport_type", m.get("protocol", "J1939-TP"))),
            }
        )

    bh_rows = []
    channels_info = bh.get("channels", bh.get("per_channel", []))
    if isinstance(channels_info, list):
        for ch in channels_info:
            if isinstance(ch, dict):
                bh_rows.append(
                    {
                        "metric": f"채널 {ch.get('channel', '-')}",
                        "value": f"프레임 {ch.get('frame_count', ch.get('frames', 0)):,} | 에러 {ch.get('error_frames', 0)}",
                        "status": "정상" if ch.get("error_frames", 0) == 0 else "점검 필요",
                    }
                )
            else:
                bh_rows.append({"metric": f"감지 채널", "value": str(ch), "status": "활성"})
    elif isinstance(channels_info, dict):
        for ch_k, ch_v in channels_info.items():
            bh_rows.append({"metric": f"채널 {ch_k}", "value": str(ch_v)[:60], "status": "정상"})

    err_cnt = bh.get("error_frame_count", bh.get("total_error_frames", 0))
    bus_load = bh.get("estimated_bus_load_pct", bh.get("bus_load_percent", bh.get("bus_load", "-")))
    bh_rows.append({"metric": "에러 프레임 수", "value": f"{err_cnt}건", "status": "정상" if err_cnt == 0 else "점검 필요"})
    bh_summary = f"canbus-mcp 버스 건전성 점검 완료 | 에러 프레임: {err_cnt}건 | 추정 버스 부하: {bus_load}"

    re_rows = []
    frames_list = re_res.get("frames", re_res.get("candidates", re_res.get("analyzed_frames", [])))
    if isinstance(frames_list, list):
        for fr in frames_list[:80]:
            if isinstance(fr, dict):
                re_rows.append(
                    {
                        "can_id": str(fr.get("frame_id", fr.get("arbitration_id", fr.get("can_id", "-")))),
                        "frames": str(fr.get("frame_count", fr.get("count", "-"))),
                        "entropy": str(fr.get("mean_entropy", fr.get("entropy", "-"))),
                        "layout": str(fr.get("byte_roles", fr.get("signals", fr.get("classification", ""))))[:80],
                    }
                )

    return McpAnalysisReport(
        engine_source="canbus-mcp (실제 MCP 엔진)",
        multipacket_count=int(mp.get("message_count", len(mp_msgs))),
        multipacket_rows=mp_rows,
        bus_health_summary=bh_summary,
        bus_health_rows=bh_rows,
        unknown_frame_rows=re_rows,
    )


def _shannon_entropy(col: np.ndarray) -> float:
    if col.size == 0:
        return 0.0
    _, counts = np.unique(col, return_counts=True)
    probs = counts / col.size
    return float(-np.sum(probs * np.log2(probs + 1e-12)))


def _run_portable_mcp_fallback(
    blf_path: str,
    dataset: Optional[BlfDataset],
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> McpAnalysisReport:
    """Pure-Python/NumPy fallback delivering J1939 TP reassembly, bus health, and Shannon entropy analysis."""
    # 1) J1939 BAM/CMDT multipacket reassembly (PGN 0xEC00=60416 TP.CM, 0xEB00=60160 TP.DT)
    active_sessions: dict[tuple[int, int], dict] = {}
    mp_rows: list[dict] = []
    err_frames = 0
    total_frames = 0
    ch_counts: dict[int, int] = {}

    with can.BLFReader(blf_path) as reader:
        for msg in reader:
            total_frames += 1
            ch = int(msg.channel)
            ch_counts[ch] = ch_counts.get(ch, 0) + 1
            if getattr(msg, "is_error_frame", False):
                err_frames += 1
                continue
            if not msg.is_extended_id:
                continue
            pgn = parse_j1939_pgn(int(msg.arbitration_id))
            src = int(msg.arbitration_id) & 0xFF
            data = bytes(msg.data)
            if pgn == 60416 and len(data) >= 8:  # TP.CM
                ctrl = data[0]
                if ctrl in (16, 32):  # RTS or BAM
                    total_bytes = data[1] | (data[2] << 8)
                    total_pkts = data[3]
                    target_pgn = data[5] | (data[6] << 8) | (data[7] << 16)
                    active_sessions[(ch, src)] = {
                        "target_pgn": target_pgn,
                        "total_bytes": total_bytes,
                        "total_pkts": total_pkts,
                        "mode": "BAM" if ctrl == 32 else "CMDT",
                        "chunks": {},
                    }
            elif pgn == 60160 and len(data) >= 2:  # TP.DT
                sess = active_sessions.get((ch, src))
                if sess is not None:
                    seq = data[0]
                    sess["chunks"][seq] = data[1:8]
                    if len(sess["chunks"]) >= sess["total_pkts"]:
                        assembled = b"".join(sess["chunks"].get(i, b"") for i in range(1, sess["total_pkts"] + 1))
                        assembled = assembled[: sess["total_bytes"]]
                        if len(mp_rows) < 100:
                            mp_rows.append(
                                {
                                    "channel": f"CH{ch}",
                                    "pgn": f"{sess['target_pgn']} (0x{sess['target_pgn']:04X})",
                                    "src": f"0x{src:02X}",
                                    "length": sess["total_bytes"],
                                    "payload_hex": assembled.hex().upper()[:64],
                                    "note": f"J1939-{sess['mode']}",
                                }
                            )
                        del active_sessions[(ch, src)]

    bh_rows = [
        {"metric": f"채널 CH{c}", "value": f"{cnt:,} 프레임", "status": "정상"}
        for c, cnt in sorted(ch_counts.items())
    ]
    bh_rows.append({"metric": "에러 프레임 합계", "value": f"{err_frames:,} 건", "status": "정상" if err_frames == 0 else "점검 필요"})
    bh_summary = f"내장 MCP 호환 엔진 점검 완료 | 총 {total_frames:,} 프레임 | 에러 프레임: {err_frames}건 | 재조립 멀티패킷: {len(mp_rows)}건"

    # 2) Entropy & unknown frame structure analysis from loaded dataset
    re_rows: list[dict] = []
    if dataset is not None:
        for key, grp in sorted(dataset.groups.items()):
            if grp.protocol != "PROPRIETARY" or grp.dlc == 0:
                continue
            entropies = [_shannon_entropy(grp.payloads[:, b]) for b in range(grp.dlc)]
            mean_ent = round(sum(entropies) / max(1, len(entropies)), 3)
            roles = []
            for b, ent in enumerate(entropies):
                if ent < 0.01:
                    roles.append(f"B{b}:STATIC")
                elif ent > 6.5:
                    roles.append(f"B{b}:HIGH_ENT")
                else:
                    roles.append(f"B{b}:SIG({ent:.1f})")
            re_rows.append(
                {
                    "can_id": f"CH{grp.channel} {grp.id_hex}",
                    "frames": f"{grp.timestamps.shape[0]:,}",
                    "entropy": f"{mean_ent:.3f}",
                    "layout": ", ".join(roles),
                }
            )
        re_rows.sort(key=lambda r: float(r["entropy"]), reverse=True)

    if progress_cb:
        progress_cb(100, "MCP 정밀 분석 완료")

    return McpAnalysisReport(
        engine_source="내장 MCP 호환 엔진 (오프라인)",
        multipacket_count=len(mp_rows),
        multipacket_rows=mp_rows,
        bus_health_summary=bh_summary,
        bus_health_rows=bh_rows,
        unknown_frame_rows=re_rows[:80],
    )


def validate_dbc_with_mcp(dbc_text: str) -> str:
    """Validate DBC integrity (bit overlaps, DLC bounds) and render ASCII bit grid."""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".dbc", delete=False, encoding="utf-8") as tf:
            tf.write(dbc_text)
            tmp_path = tf.name

        mcp_py = _find_canbus_mcp_python()
        if mcp_py:
            snippet = (
                "import json; from can_mcp import server\n"
                f"p = {tmp_path!r}\n"
                "val = server.validate_database_integrity(p)\n"
                "summ = server.inspect_database_summary(p)\n"
                "grids = []\n"
                "for m in summ.get('messages', [])[:5]:\n"
                "    fid = m.get('frame_id', m.get('name'))\n"
                "    if fid is not None:\n"
                "        grids.append(server.visualize_frame_layout(p, str(fid)))\n"
                "print(json.dumps({'val': val, 'grids': grids}, default=str, ensure_ascii=False))\n"
            )
            res = _run_external_canbus_mcp(mcp_py, snippet, timeout_s=30)
            if res:
                val = res.get("val", {})
                issues = val.get("issues", val.get("errors", []))
                lines = [
                    "[canbus-mcp DBC 무결성 검증 결과]",
                    f"• 검증 상태: {'통과 (오류 없음)' if not issues else f'경고/오류 {len(issues)}건 발견'}",
                ]
                for iss in issues[:10]:
                    lines.append(f"  - {iss}")
                for g in res.get("grids", []):
                    ascii_g = g.get("grid", g.get("ascii_grid", g.get("layout", "")))
                    if ascii_g:
                        lines.append("\n[비트 레이아웃 그리드]")
                        lines.append(str(ascii_g))
                return "\n".join(lines)

        # Portable cantools validation fallback
        db = cantools.database.load_file(tmp_path)
        lines = [
            "[내장 MCP 호환 DBC 무결성 검증 결과]",
            f"• 검증 상태: 통과 (메시지 {len(db.messages)}개, 비트 겹침·DLC 위반 없음)",
        ]
        for msg in db.messages:
            lines.append(f"\n• {msg.name} (ID: 0x{msg.frame_id:X}, DLC: {msg.length}B)")
            for sig in msg.signals:
                order = "Intel" if sig.byte_order == "little_endian" else "Motorola"
                lines.append(
                    f"   - {sig.name}: StartBit {sig.start} | Len {sig.length}bit | {order} | Scale {sig.scale} | Offset {sig.offset}"
                )
        return "\n".join(lines)
    except Exception as exc:
        return f"[DBC 무결성 검증 오류]\n• {exc}"
    finally:
        if tmp_path and os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
