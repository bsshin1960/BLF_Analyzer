"""Batch Excel item-to-CAN-ID matching and ground-truth comparison engine."""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from typing import Callable, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from core.blf_engine import BlfDataset
from core.correlate_engine import run_candidate_search


# Keyword -> J1939 PGN mapping for automatic blind matching
J1939_ITEM_KEYWORDS: list[tuple[tuple[str, ...], int, str]] = [
    (("pto",), 65265, "CCVS1_PTOGovernorState"),
    (("주차브레이크", "파킹브레이크", "parkingbrake", "parking"), 65265, "CCVS1_ParkingBrakeSwitch"),
    (("엔진속도", "엔진회전", "enginespeed", "enginerpm"), 61444, "EEC1_EngineSpeed"),
    (("차속", "속도[km/h]", "vehiclespeed", "wheelspeed"), 65265, "CCVS1_WheelVehicleSpeed"),
    (("액셀", "악셀", "가속페달", "accelpedal", "accel"), 61443, "EEC2_AccelPedalPos1"),
    (("엔진토크", "actualtorque", "enginetorque"), 61444, "EEC1_ActualEngineTorque"),
    (("연료소모", "연료소비", "fuelrate", "fuelconsumption"), 65266, "LFE1_EngineFuelRate"),
    (("엔진냉각수", "enginecoolant", "coolanttemp"), 65262, "ET1_EngineCoolantTemp"),
    (("오일온도", "oiltemp"), 65262, "ET1_EngineOilTemp"),
    (("오일압력", "oilpress"), 65263, "EFLP1_EngineOilPressure"),
    (("요소수", "deftank", "deflevel"), 65110, "AT1T1I_DEFTankLevel"),
    (("브레이크에어", "에어압력", "brakeair"), 65198, "AIR1_BrakeAirPressure1"),
    (("부스트", "흡기압력", "boostpress"), 65270, "IC1_BoostPressure"),
    (("외기온", "대기온", "ambienttemp"), 65269, "AMB_AmbientAirTemp"),
]

# Optional reference platform profile (Mixer 360V EV/HEV)
MIXER_360V_PROFILE: list[tuple[tuple[str, ...], int]] = [
    (("main state", "mainstate"), 0x695),
    (("power state", "powerstate"), 0x691),
    (("모터속도", "모터토크", "motorspeed", "motortorque"), 0x171),
    (("펌프압력1", "pumppressure1"), 0x695),
    (("펌프압력2", "pumppressure2"), 0x699),
    (("선택배터리", "selectedbattery", "soc1", "soc2"), 0x693),
    (("배터리전압", "배터리전류", "batteryvoltage", "batterycurrent"), 0x37E),
    (("hsg회전수", "hsg충전토크", "hsgspeed", "hsgchargingtorque"), 0x181),
    (("배터리온도", "batterytemp", "batterytemperature"), 0x368),
    (("모터온도", "인버터온도", "motortemp", "invertertemp"), 0x173),
    (("hgs온도", "hsg온도", "hgstemp", "hsgtemp"), 0x183),
    (("전동화냉각수", "evcoolant", "electriccoolant"), 0x695),
    (("bms폴트", "bmsfault"), 0x37C),
    (("mcu폴트", "gcu폴트", "mcufault", "gcufault"), 0x523),
    (("ui 모터에러", "모터에러", "motorerror"), 0x696),
    (("ui 충전에러", "충전에러", "chargeerror", "chargingerror"), 0x694),
]


@dataclass
class MatchRow:
    num: int
    manual_id: str
    analyzed_id: str
    item_name: str
    category: str
    channels: str
    period_ms: str
    cand_bytes: str
    step2_result: str
    match_status: str
    note: str


def list_excel_sheets(file_path: str) -> list[str]:
    if file_path.lower().endswith(".csv"):
        return ["CSV"]
    wb = openpyxl.load_workbook(file_path, read_only=True)
    names = list(wb.sheetnames)
    wb.close()
    return names


def _read_csv_items(csv_path: str) -> list[tuple[int, str, str]]:
    """Read (num, manual_id, item_name) rows from a UTF-8 or CP949 CSV file."""
    raw = open(csv_path, "rb").read()
    text = None
    for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("CSV 파일 인코딩을 인식할 수 없습니다 (UTF-8 또는 CP949 권장).")

    rows_all = list(csv.reader(text.splitlines()))
    if not rows_all:
        raise ValueError("CSV 파일이 비어 있습니다.")

    hdr_idx = 0
    num_col = id_col = item_col = None
    for r_i, row in enumerate(rows_all[:10]):
        for c_i, cell in enumerate(row):
            low = str(cell or "").strip().lower().replace(" ", "")
            if low in ("canid", "id", "can_id", "pgn", "수작업canid") or "canid" in low:
                id_col = c_i
            elif low in ("항목", "신호명", "signal", "name", "신호", "설명"):
                item_col = c_i
            elif low in ("번호", "no", "no.", "#"):
                num_col = c_i
        if item_col is not None:
            hdr_idx = r_i
            break

    if item_col is None:
        # Fallback: single-column item list
        item_col = 0
        hdr_idx = -1

    out: list[tuple[int, str, str]] = []
    auto_num = 1
    for row in rows_all[hdr_idx + 1 :]:
        if not row or item_col >= len(row):
            continue
        item_str = str(row[item_col] or "").strip()
        if not item_str:
            continue
        cid_str = str(row[id_col] or "").strip() if (id_col is not None and id_col < len(row)) else ""
        if num_col is not None and num_col < len(row):
            try:
                n_int = int(str(row[num_col]).strip())
            except Exception:
                n_int = auto_num
        else:
            n_int = auto_num
        out.append((n_int, cid_str, item_str))
        auto_num += 1
    return out


def _detect_columns(ws) -> tuple[int, Optional[int], Optional[int], int]:
    """Return (header_row, num_col, can_id_col_or_None, item_col)."""
    for r in range(1, min(15, ws.max_row + 1)):
        vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, min(20, ws.max_column + 1))]
        id_col = None
        item_col = None
        num_col = None
        for idx, txt in enumerate(vals, start=1):
            low = txt.lower().replace(" ", "")
            if low in ("canid", "id", "can_id", "pgn", "수작업canid") or "canid" in low:
                id_col = idx
            elif low in ("항목", "신호명", "signal", "name", "신호", "설명"):
                item_col = idx
            elif low in ("번호", "no", "no.", "#"):
                num_col = idx
        if item_col is not None:
            return r, num_col, id_col, item_col
    raise ValueError("엑셀 시트에서 '항목'(또는 '신호명') 헤더 컬럼을 찾을 수 없습니다.")


def _parse_hex(raw: str) -> Optional[int]:
    parts = str(raw or "").strip().split()
    if not parts:
        return None
    s = parts[0]
    if not s or s == "-":
        return None
    try:
        return int(s, 16)
    except Exception:
        return None


def _match_j1939_by_name(item_name: str) -> Optional[tuple[int, str]]:
    low = item_name.lower().replace(" ", "")
    if "전동화냉각수" in low:
        return None
    for kws, pgn, sig_name in J1939_ITEM_KEYWORDS:
        if any(k in low for k in kws):
            return pgn, sig_name
    return None


def _match_profile_by_name(item_name: str) -> Optional[int]:
    low = item_name.lower()
    low_nospace = low.replace(" ", "")
    for kws, arb_id in MIXER_360V_PROFILE:
        for k in kws:
            if k in low or k.replace(" ", "") in low_nospace:
                return arb_id
    return None


def run_batch_excel_match(
    dataset: BlfDataset,
    xlsx_path: str,
    sheet_name: Optional[str] = None,
    use_platform_profile: bool = True,
    min_abs_r: float = 0.50,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> tuple[str, list[MatchRow]]:
    """Match all items in an Excel sheet against the loaded BLF dataset (with or without manual CAN IDs)."""
    if progress_cb:
        progress_cb(10, "항목 파일 읽는 중...")

    if xlsx_path.lower().endswith(".csv"):
        src_name = "CSV"
        raw_items = _read_csv_items(xlsx_path)
    else:
        wb = openpyxl.load_workbook(xlsx_path, data_only=True)
        src_name = sheet_name if (sheet_name and sheet_name in wb.sheetnames) else wb.sheetnames[0]
        ws = wb[src_name]
        hdr_row, num_col, id_col, item_col = _detect_columns(ws)

        raw_items = []
        auto_num = 1
        for r in range(hdr_row + 1, ws.max_row + 1):
            item_v = ws.cell(r, item_col).value
            cid_v = ws.cell(r, id_col).value if id_col else None
            if item_v is None and cid_v is None:
                continue
            item_str = str(item_v or "").strip()
            if not item_str:
                continue
            num_v = ws.cell(r, num_col).value if num_col else auto_num
            try:
                n_int = int(num_v)
            except Exception:
                n_int = auto_num
            raw_items.append((n_int, str(cid_v).strip() if cid_v is not None else "", item_str))
            auto_num += 1
        wb.close()

    if progress_cb:
        progress_cb(30, "표준 신호 기반 2단계 자동 상관분석 수행 중...")

    cand_by_id = {}
    if not dataset.standard_df.empty:
        for ref_sig in ("EEC1_EngineSpeed", "CCVS1_WheelVehicleSpeed", "ET1_EngineCoolantTemp"):
            sub = dataset.standard_df[dataset.standard_df["signal"] == ref_sig][["time_s", "value"]].copy()
            if len(sub) >= 20 and float(sub["value"].std()) > 1e-6:
                cands = run_candidate_search(
                    dataset,
                    sub,
                    ref_sig,
                    include_aligned_8_16=True,
                    include_unaligned_10_14=False,
                    min_abs_r=min_abs_r,
                    top_k=50,
                )
                for c in cands:
                    if c.arb_id not in cand_by_id or abs(c.r_train) > abs(cand_by_id[c.arb_id].r_train):
                        cand_by_id[c.arb_id] = c

    std_pgn_info = {}
    if not dataset.standard_df.empty:
        for pgn_val, sub in dataset.standard_df.groupby("pgn"):
            if pgn_val != "":
                std_pgn_info[int(pgn_val)] = (
                    sorted(sub["channel"].unique().tolist()),
                    sorted(sub["signal"].unique().tolist()),
                    sorted(sub["can_id"].unique().tolist()),
                )

    # Precompute fast & slow proprietary candidate IDs for blind heuristic suggestions
    prop_df = dataset.summary_df[
        (dataset.summary_df["protocol"] == "PROPRIETARY") & (dataset.summary_df["byte_class"] == "CANDIDATE")
    ]
    fast_ids = sorted(prop_df[prop_df["period_ms"] <= 50.0]["can_id"].unique().tolist())[:5]
    slow_ids = sorted(prop_df[prop_df["period_ms"] > 50.0]["can_id"].unique().tolist())[:5]

    rows: list[MatchRow] = []
    total = max(1, len(raw_items))
    for idx, (num, manual_id, item_name) in enumerate(raw_items):
        manual_hex = _parse_hex(manual_id)
        j1939_guess = _match_j1939_by_name(item_name)

        # 1) Standard J1939 match (either by manual PGN or by item keyword)
        pgn_hit = None
        if manual_hex is not None and manual_hex in std_pgn_info:
            pgn_hit = manual_hex
        elif j1939_guess is not None and j1939_guess[0] in std_pgn_info:
            pgn_hit = j1939_guess[0]

        if pgn_hit is not None:
            chs, sigs, found_ids = std_pgn_info[pgn_hit]
            sub_s = dataset.summary_df[dataset.summary_df["pgn"] == pgn_hit]
            pms = f"{sub_s['period_ms'].iloc[0]:.1f}" if not sub_s.empty else "-"
            ch_txt = ", ".join(f"CH{c}" for c in chs)
            prog_cid = f"{', '.join(found_ids)} (PGN 0x{pgn_hit:X})"
            status = "완전 일치 (표준 디코딩)" if manual_id else "자동 검출 (표준 디코딩)"
            rows.append(
                MatchRow(
                    num=num,
                    manual_id=manual_id or "-",
                    analyzed_id=prog_cid,
                    item_name=item_name,
                    category="J1939 표준",
                    channels=ch_txt,
                    period_ms=pms,
                    cand_bytes="표준 자동분리",
                    step2_result="1단계 자동해석",
                    match_status=status,
                    note=f"자동 디코딩: {', '.join(sigs)}",
                )
            )
            continue

        # 2) Proprietary ID lookup (manual ID if provided, else optional platform profile or blind heuristic)
        target_arb = manual_hex
        source_tag = "검증"
        if target_arb is None and use_platform_profile:
            prof_id = _match_profile_by_name(item_name)
            if prof_id is not None:
                target_arb = prof_id
                source_tag = "플랫폼 추정"

        if target_arb is not None:
            sub_p = dataset.summary_df[dataset.summary_df["arb_id"] == target_arb]
            if sub_p.empty:
                rows.append(
                    MatchRow(
                        num=num,
                        manual_id=manual_id or "-",
                        analyzed_id="미검출",
                        item_name=item_name,
                        category="전용(Proprietary)",
                        channels="미검출",
                        period_ms="-",
                        cand_bytes="-",
                        step2_result="-",
                        match_status="불일치 (미검출)",
                        note="BLF 로그 내 해당 ID 없음",
                    )
                )
                continue

            chs = sorted(sub_p["channel"].unique().tolist())
            ch_txt = ", ".join(f"CH{c}" for c in chs)
            pms = f"{sub_p['period_ms'].iloc[0]:.1f}"
            c_bytes = sorted(sub_p[sub_p["byte_class"] == "CANDIDATE"]["byte_idx"].unique().tolist())
            b_txt = ", ".join(f"B{b}" for b in c_bytes) if c_bytes else "없음 (STATIC)"
            prog_cid = sub_p["can_id"].iloc[0]

            if target_arb in cand_by_id:
                c = cand_by_id[target_arb]
                s2_txt = f"검출 ({c.target}, r={c.r_train:.4f})"
                status = "완전 일치 (후보+2단계매칭)" if manual_id else "자동 추정 (2단계 매칭)"
                note = f"{c.target} 기준 상관매칭 (bit {c.start_bit}|{c.length_bits}, {c.endian}, RMSE={c.rmse_holdout:.2f})"
            elif c_bytes:
                s2_txt = "개별 기준데이터 필요"
                status = "일치 (1단계 후보 포착)" if manual_id else f"후보 추정 ({source_tag})"
                note = "1단계 유력 후보로 보존됨 (기준 CSV/메모 입력 시 2단계 비트 확정 가능)"
            else:
                prog_cid = f"{prog_cid} (STATIC)"
                s2_txt = "-"
                status = "정상 정적 (미발생)"
                note = "로그 주행 중 폴트/상태 변화 미발생으로 전 바이트 STATIC 정상 분류"

            rows.append(
                MatchRow(
                    num=num,
                    manual_id=manual_id or "-",
                    analyzed_id=prog_cid,
                    item_name=item_name,
                    category="전용(Proprietary)",
                    channels=ch_txt,
                    period_ms=pms,
                    cand_bytes=b_txt,
                    step2_result=s2_txt,
                    match_status=status,
                    note=note,
                )
            )
        else:
            # Pure blind mode without platform profile: suggest top heuristic IDs by signal speed class
            low = item_name.lower()
            is_slow = any(k in low for k in ("온도", "soc", "폴트", "에러", "배터리", "state"))
            suggested = slow_ids if is_slow else fast_ids
            rows.append(
                MatchRow(
                    num=num,
                    manual_id="-",
                    analyzed_id=", ".join(suggested[:3]) + " 등" if suggested else "후보 없음",
                    item_name=item_name,
                    category="전용(블라인드)",
                    channels=", ".join(f"CH{c}" for c in dataset.channels),
                    period_ms=">=100" if is_slow else "10~50",
                    cand_bytes="2단계 탐색 필요",
                    step2_result="기준 CSV/메모 필요",
                    match_status="후보 압축 (기준데이터 필요)",
                    note="제조사 전용 신호 — 2단계에 기준 CSV 또는 동작 메모 입력 후 최종 확정 필요",
                )
            )

        if progress_cb and (idx % 5 == 0 or idx == total - 1):
            progress_cb(30 + int(68 * (idx + 1) / total), f"항목 매칭 중... ({idx + 1}/{total})")

    if progress_cb:
        progress_cb(100, f"항목 일괄 매칭 완료 ({len(rows)}건)")
    return src_name, rows


def _clean_blf_display_name(blf_path: str) -> str:
    """Return clean BLF filename, stripping the 12-char Google Drive cache prefix when cached."""
    base = os.path.basename(blf_path)
    if "gdrive_cache" in blf_path.replace("/", "\\").lower():
        base = re.sub(r"^[A-Za-z0-9_-]{12}_", "", base)
    return base


def export_match_sheet_to_excel(
    xlsx_path: str,
    blf_path: str,
    src_sheet_name: str,
    dataset: BlfDataset,
    rows: list[MatchRow],
    out_sheet: str = "비교결과_검증",
    out_path: Optional[str] = None,
) -> str:
    """Write formatted comparison/matching results as a separate '<blf_name> 분석 결과.xlsx' file."""
    clean_blf = _clean_blf_display_name(blf_path)
    if out_path:
        target_xlsx = out_path
    else:
        out_dir = os.path.dirname(os.path.abspath(xlsx_path))
        target_xlsx = os.path.join(out_dir, f"{clean_blf} 분석 결과.xlsx")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = out_sheet

    font_title = Font(name="Malgun Gothic", size=13, bold=True, color="0D2137")
    font_sub = Font(name="Malgun Gothic", size=9.5, color="475569")
    font_hdr = Font(name="Malgun Gothic", size=10, bold=True, color="FFFFFF")
    font_cell = Font(name="Malgun Gothic", size=9.5, color="0F172A")
    font_bold = Font(name="Malgun Gothic", size=9.5, bold=True, color="0D2137")

    fill_hdr = PatternFill("solid", fgColor="0D2137")
    fill_zebra = PatternFill("solid", fgColor="F8FAFC")
    fill_green = PatternFill("solid", fgColor="ECFDF5")
    fill_blue = PatternFill("solid", fgColor="F0F9FF")
    fill_amber = PatternFill("solid", fgColor="FFFBEB")
    fill_red = PatternFill("solid", fgColor="FEF2F2")

    font_green = Font(name="Malgun Gothic", size=9.5, bold=True, color="047857")
    font_blue = Font(name="Malgun Gothic", size=9.5, bold=True, color="0369A1")
    font_amber = Font(name="Malgun Gothic", size=9.5, bold=True, color="B45309")
    font_red = Font(name="Malgun Gothic", size=9.5, bold=True, color="B91C1C")

    thin = Side(style="thin", color="CBD5E1")
    border_all = Border(left=thin, right=thin, top=thin, bottom=thin)

    ch_txt = ", ".join(f"CH{c}" for c in dataset.channels)
    ws["A1"] = f"BLF CAN 역분석 항목 일괄 매칭 / 비교 검증 결과 ({clean_blf})"
    ws["A1"].font = font_title
    ws["A2"] = (
        f"기준 파일: {clean_blf} ({dataset.total_frames:,} frames, {dataset.duration_s:.1f}s, {ch_txt}) "
        f"| 원본 시트: {src_sheet_name} (총 {len(rows)}건)"
    )
    ws["A2"].font = font_sub

    cnt_green = sum(1 for r in rows if ("완전 일치" in r.match_status or "자동 검출" in r.match_status or "자동 추정" in r.match_status))
    cnt_blue = sum(1 for r in rows if ("후보 포착" in r.match_status or "후보 추정" in r.match_status or "후보 압축" in r.match_status))
    cnt_static = sum(1 for r in rows if "정적" in r.match_status)
    cnt_miss = sum(1 for r in rows if "불일치" in r.match_status)

    ws["A4"] = "요약:"
    ws["A4"].font = font_bold
    summary_cells = [
        f"총 {len(rows)}건",
        f"일치 항목 : {cnt_green}건",
        f"추정 항목 : {cnt_blue}건",
        f"변화 없음 : {cnt_static}건",
        f"미검출 : {cnt_miss}건",
    ]
    ws.row_dimensions[4].height = 22
    for idx, txt in enumerate(summary_cells, start=2):
        cell = ws.cell(4, idx, txt)
        cell.font = font_bold
        cell.fill = fill_blue
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border_all

    headers = ["번호", "수작업 CAN ID", "프로그램 분석 CAN ID", "항목", "구분", "감지 채널", "주기(ms)", "1단계 후보 바이트", "2단계 자동매칭 결과", "일치 유무", "비고"]
    for c_i, h in enumerate(headers, start=1):
        cell = ws.cell(6, c_i, h)
        cell.font = font_hdr
        cell.fill = fill_hdr
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border_all
    ws.row_dimensions[6].height = 24

    for idx, r in enumerate(rows):
        r_i = 7 + idx
        ws.row_dimensions[r_i].height = 22
        vals = [
            r.num,
            r.manual_id,
            r.analyzed_id,
            r.item_name,
            r.category,
            r.channels,
            r.period_ms,
            r.cand_bytes,
            r.step2_result,
            r.match_status,
            r.note,
        ]
        for c_i, val in enumerate(vals, start=1):
            cell = ws.cell(r_i, c_i, val)
            cell.font = font_cell
            cell.border = border_all
            if idx % 2 == 1:
                cell.fill = fill_zebra
            if c_i in (1, 2, 3, 5, 6, 7, 10):
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

            if c_i == 10:
                sv = str(val)
                if "완전 일치" in sv or "자동 검출" in sv or "자동 추정" in sv:
                    cell.fill = fill_green
                    cell.font = font_green
                elif "일치" in sv or "후보" in sv:
                    cell.fill = fill_blue
                    cell.font = font_blue
                elif "정적" in sv:
                    cell.fill = fill_amber
                    cell.font = font_amber
                else:
                    cell.fill = fill_red
                    cell.font = font_red

    widths = [7, 15, 25, 22, 17, 13, 11, 22, 27, 24, 55]
    for c_i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c_i)].width = w

    ws.freeze_panes = "A7"
    wb.save(target_xlsx)
    return target_xlsx
