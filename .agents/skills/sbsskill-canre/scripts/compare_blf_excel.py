"""Portable BLF vs Excel Auto-Analysis & Comparison Script for workspace sbsskill-canre."""
from __future__ import annotations

import argparse
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
WORKSPACE_DIR = os.path.abspath(os.path.join(SKILL_DIR, "..", "..", ".."))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from blf_engine import load_and_preprocess_blf
from correlate_engine import run_candidate_search


J1939_ITEM_KEYWORDS: list[tuple[tuple[str, ...], int]] = [
    (("pto",), 65265),
    (("주차브레이크", "파킹브레이크", "parking"), 65265),
    (("차속", "속도[km/h]", "vehiclespeed", "speed"), 65265),
    (("액셀", "악셀", "가속페달", "accel"), 61443),
    (("엔진속도", "엔진회전", "enginespeed", "enginerpm"), 61444),
    (("엔진토크", "actualtorque"), 61444),
    (("연료소모", "연료소비", "fuelrate"), 65266),
    (("엔진냉각수", "coolanttemp"), 65262),
    (("오일온도", "oiltemp"), 65262),
    (("오일압력", "oilpress"), 65263),
    (("요소수", "def"), 65110),
    (("브레이크에어", "에어압력"), 65198),
    (("부스트", "흡기압력"), 65270),
    (("외기온", "대기온"), 65269),
]

MIXER_360V_PROFILE: list[tuple[tuple[str, ...], int]] = [
    (("main state", "mainstate"), 0x695),
    (("power state", "powerstate"), 0x691),
    (("모터속도", "모터토크"), 0x171),
    (("펌프압력1",), 0x695),
    (("펌프압력2",), 0x699),
    (("선택배터리", "soc1", "soc2"), 0x693),
    (("배터리전압", "배터리전류"), 0x37E),
    (("hsg회전수", "hsg충전토크"), 0x181),
    (("배터리온도",), 0x368),
    (("모터온도", "인버터온도"), 0x173),
    (("hgs온도", "hsg온도"), 0x183),
    (("전동화냉각수",), 0x695),
    (("bms폴트",), 0x37C),
    (("mcu폴트", "gcu폴트"), 0x523),
    (("ui 모터에러", "모터에러"), 0x696),
    (("ui 충전에러", "충전에러"), 0x694),
]


def _find_header_and_cols(ws) -> tuple[int, int | None, int | None, int]:
    for r in range(1, min(15, ws.max_row + 1)):
        vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, min(20, ws.max_column + 1))]
        id_col = item_col = num_col = None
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


def _parse_hex_id(raw: str) -> int | None:
    parts = str(raw or "").strip().split()
    if not parts or parts[0] == "-":
        return None
    try:
        return int(parts[0], 16)
    except Exception:
        return None


def _match_j1939_pgn(item_name: str) -> int | None:
    low = item_name.lower().replace(" ", "")
    if "전동화냉각수" in low:
        return None
    for kws, pgn in J1939_ITEM_KEYWORDS:
        if any(k in low for k in kws):
            return pgn
    return None


def _match_profile_id(item_name: str) -> int | None:
    low = item_name.lower()
    low_ns = low.replace(" ", "")
    for kws, aid in MIXER_360V_PROFILE:
        for k in kws:
            if k in low or k.replace(" ", "") in low_ns:
                return aid
    return None


def compare_blf_and_excel(
    blf_path: str,
    xlsx_path: str,
    sheet_name: str | None = None,
    out_sheet: str = "비교결과_검증",
    min_abs_r: float = 0.50,
    use_profile: bool = True,
    obd_dbc_path: str | None = None,
) -> None:
    if obd_dbc_path is None:
        for cand_dbc in (
            os.path.join(WORKSPACE_DIR, "assets", "obd2-dbc", "OBD-v4.4.dbc"),
            os.path.join(os.path.dirname(xlsx_path), "assets", "obd2-dbc", "OBD-v4.4.dbc"),
        ):
            if os.path.isfile(cand_dbc):
                obd_dbc_path = cand_dbc
                break

    ds = load_and_preprocess_blf(blf_path, obd_dbc_path=obd_dbc_path)

    cand_by_id = {}
    if not ds.standard_df.empty:
        for ref_sig in ("EEC1_EngineSpeed", "CCVS1_WheelVehicleSpeed", "ET1_EngineCoolantTemp"):
            sub = ds.standard_df[ds.standard_df["signal"] == ref_sig][["time_s", "value"]].copy()
            if len(sub) >= 20 and float(sub["value"].std()) > 1e-6:
                cands = run_candidate_search(
                    ds, sub, ref_sig, include_aligned_8_16=True, include_unaligned_10_14=False, min_abs_r=min_abs_r, top_k=50
                )
                for c in cands:
                    if c.arb_id not in cand_by_id or abs(c.r_train) > abs(cand_by_id[c.arb_id].r_train):
                        cand_by_id[c.arb_id] = c

    wb = openpyxl.load_workbook(xlsx_path)
    src_name = sheet_name if (sheet_name and sheet_name in wb.sheetnames) else wb.sheetnames[0]
    src_ws = wb[src_name]
    hdr_row, num_col, id_col, item_col = _find_header_and_cols(src_ws)

    gt_rows = []
    auto_num = 1
    for r in range(hdr_row + 1, src_ws.max_row + 1):
        item_val = src_ws.cell(r, item_col).value
        cid_val = src_ws.cell(r, id_col).value if id_col else None
        if item_val is None and cid_val is None:
            continue
        item_str = str(item_val or "").strip()
        if not item_str:
            continue
        num_val = src_ws.cell(r, num_col).value if num_col else auto_num
        gt_rows.append((num_val if num_val is not None else auto_num, str(cid_val).strip() if cid_val is not None else "", item_str))
        auto_num += 1

    if out_sheet in wb.sheetnames:
        del wb[out_sheet]
    ws = wb.create_sheet(title=out_sheet)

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

    ch_summary = ", ".join(f"CH{c}" for c in ds.channels)
    ws["A1"] = f"BLF CAN 역분석 자동 분석 / 검증 결과 ({os.path.basename(blf_path)})"
    ws["A1"].font = font_title
    ws["A2"] = (
        f"기준 파일: {os.path.basename(blf_path)} ({ds.total_frames:,} frames, {ds.duration_s:.1f}s, {ch_summary}) "
        f"| 원본 시트: {src_name} (총 {len(gt_rows)}개 항목)"
    )
    ws["A2"].font = font_sub

    std_pgn_info = {}
    if not ds.standard_df.empty:
        for pgn_val, sub in ds.standard_df.groupby("pgn"):
            if pgn_val != "":
                std_pgn_info[int(pgn_val)] = (
                    sorted(sub["channel"].unique().tolist()),
                    sorted(sub["signal"].unique().tolist()),
                    sorted(sub["can_id"].unique().tolist()),
                )

    prop_df = ds.summary_df[(ds.summary_df["protocol"] == "PROPRIETARY") & (ds.summary_df["byte_class"] == "CANDIDATE")]
    fast_ids = sorted(prop_df[prop_df["period_ms"] <= 50.0]["can_id"].unique().tolist())[:3]
    slow_ids = sorted(prop_df[prop_df["period_ms"] > 50.0]["can_id"].unique().tolist())[:3]

    out_rows = []
    cnt_green = cnt_blue = cnt_static = cnt_miss = 0

    for num, cid_str, item_name in gt_rows:
        manual_hex = _parse_hex_id(cid_str)
        j1939_pgn = manual_hex if (manual_hex in std_pgn_info) else _match_j1939_pgn(item_name)

        if j1939_pgn is not None and j1939_pgn in std_pgn_info:
            chs, sigs, found_ids = std_pgn_info[j1939_pgn]
            sub_s = ds.summary_df[ds.summary_df["pgn"] == j1939_pgn]
            pms = f"{sub_s['period_ms'].iloc[0]:.1f}" if not sub_s.empty else "-"
            ch_txt = ", ".join(f"CH{c}" for c in chs)
            prog_cid = f"{', '.join(found_ids)} (PGN 0x{j1939_pgn:X})"
            match_txt = "완전 일치 (표준 디코딩)" if cid_str else "자동 검출 (표준 디코딩)"
            note = f"자동 디코딩 신호: {', '.join(sigs)}"
            out_rows.append((num, cid_str or "-", prog_cid, item_name, "J1939 표준", ch_txt, pms, "표준 자동분리", "1단계 자동해석", match_txt, note))
            cnt_green += 1
            continue

        target_arb = manual_hex
        if target_arb is None and use_profile:
            target_arb = _match_profile_id(item_name)

        if target_arb is not None:
            sub_p = ds.summary_df[ds.summary_df["arb_id"] == target_arb]
            if sub_p.empty:
                out_rows.append((num, cid_str or "-", "미검출", item_name, "전용(Proprietary)", "미검출", "-", "-", "-", "불일치 (미검출)", "BLF 로그 내 해당 ID 없음"))
                cnt_miss += 1
                continue

            chs = sorted(sub_p["channel"].unique().tolist())
            ch_txt = ", ".join(f"CH{c}" for c in chs)
            pms = f"{sub_p['period_ms'].iloc[0]:.1f}"
            c_bytes = sorted(sub_p[sub_p["byte_class"] == "CANDIDATE"]["byte_idx"].unique().tolist())
            b_txt = ", ".join(f"B{b}" for b in c_bytes) if c_bytes else "없음 (전 바이트 STATIC)"
            prog_cid = sub_p["can_id"].iloc[0]

            if target_arb in cand_by_id:
                c = cand_by_id[target_arb]
                s2_txt = f"검출 ({c.target}, r={c.r_train:.4f})"
                match_txt = "완전 일치 (후보+2단계매칭)" if cid_str else "자동 추정 (2단계 매칭)"
                note = f"{c.target} 기준 2단계 상관분석 매칭 (bit {c.start_bit}|{c.length_bits}, {c.endian}, RMSE={c.rmse_holdout:.2f})"
                cnt_green += 1
            elif c_bytes:
                s2_txt = "개별 기준데이터 필요"
                match_txt = "일치 (1단계 후보 포착)" if cid_str else "후보 추정 (플랫폼+1단계)"
                note = "1단계 유력 후보로 보존됨 (기준 CSV/메모 입력 시 2단계 비트 확정 가능)"
                cnt_blue += 1
            else:
                prog_cid = f"{prog_cid} (STATIC)"
                s2_txt = "-"
                match_txt = "정상 정적 (미발생)"
                note = "로그 주행 중 폴트/상태 변화 미발생으로 전 바이트 STATIC 정상 분류"
                cnt_static += 1

            out_rows.append((num, cid_str or "-", prog_cid, item_name, "전용(Proprietary)", ch_txt, pms, b_txt, s2_txt, match_txt, note))
        else:
            is_slow = any(k in item_name.lower() for k in ("온도", "soc", "폴트", "에러", "배터리", "state"))
            sugg = slow_ids if is_slow else fast_ids
            out_rows.append(
                (num, "-", ", ".join(sugg) + " 등", item_name, "전용(블라인드)", ch_summary, ">=100" if is_slow else "10~50", "2단계 탐색 필요", "기준 CSV/메모 필요", "후보 압축 (기준데이터 필요)", "2단계 기준 데이터 입력 후 최종 확정 필요")
            )
            cnt_blue += 1

    ws["A4"] = "요약:"
    ws["A4"].font = font_bold
    summary_vals = [f"총 {len(out_rows)}건", f"일치 항목 : {cnt_green}건", f"추정 항목 : {cnt_blue}건", f"변화 없음 : {cnt_static}건", f"미검출 : {cnt_miss}건"]
    ws.row_dimensions[4].height = 22
    for col_i, txt in enumerate(summary_vals, start=2):
        cell = ws.cell(4, col_i, txt)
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

    for idx, row_vals in enumerate(out_rows):
        r_i = 7 + idx
        ws.row_dimensions[r_i].height = 22
        for c_i, val in enumerate(row_vals, start=1):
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
    wb.save(xlsx_path)
    print(f"[sbsskill-canre] 완료: '{out_sheet}' 시트 저장 ({len(out_rows)}건 | 자동검출/일치 {cnt_green} / 후보 {cnt_blue} / 정적 {cnt_static} / 누락 {cnt_miss})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze BLF and populate comparison/matching sheet in Excel.")
    parser.add_argument("blf_path", help="Path to input .blf file")
    parser.add_argument("xlsx_path", help="Path to target .xlsx file")
    parser.add_argument("--sheet", default=None, help="Source sheet name (default: first sheet)")
    parser.add_argument("--out-sheet", default="비교결과_검증", help="Output sheet name")
    parser.add_argument("--min-r", type=float, default=0.50, help="Minimum |r| for Step 2 auto-correlation")
    parser.add_argument("--no-profile", action="store_true", help="Disable reference platform profile")
    args = parser.parse_args()
    compare_blf_and_excel(args.blf_path, args.xlsx_path, args.sheet, args.out_sheet, args.min_r, not args.no_profile)


if __name__ == "__main__":
    main()
