"""Step 5 Tab: Batch Excel Item-to-CAN-ID Matching and Verification Sheet Exporter."""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.blf_engine import BlfDataset
from core.dbc_exporter import ConfirmedSignal
from core.excel_matcher import MatchRow, export_match_sheet_to_excel, list_excel_sheets
from ui.widgets.gdrive_dialog import (
    get_active_cloud_folder,
    open_from_gdrive_with_info,
    upload_result_to_cloud,
)


# Standard J1939 signal DBC definitions: (keywords, en_name, pgn, start_bit, len, endian, signed, scale, offset, unit)
J1939_DBC_SPECS = [
    (("pto상태", "ptostate", "pto"), ("PTOState", 65265, 48, 5, "intel", False, 1.0, 0.0, "state")),
    (("주차브레이크", "파킹브레이크", "parkingbrake", "parking"), ("ParkingBrake", 65265, 2, 2, "intel", False, 1.0, 0.0, "state")),
    (("차속", "vehiclespeed", "wheelspeed"), ("VehicleSpeed", 65265, 8, 16, "intel", False, 1.0 / 256.0, 0.0, "km/h")),
    (("액셀", "악셀", "가속페달", "accelpedal", "accel"), ("AccelPedalPos", 61443, 8, 8, "intel", False, 0.4, 0.0, "%")),
    (("엔진속도", "엔진회전", "enginespeed", "enginerpm"), ("EngineSpeed", 61444, 24, 16, "intel", False, 0.125, 0.0, "rpm")),
    (("연료소모", "연료소비", "fuelrate", "fuelconsumption"), ("FuelRate", 65266, 0, 16, "intel", False, 0.05, 0.0, "L/h")),
]


class TabExcelMatch(QWidget):
    """Tab 4: Load an Excel/CSV item list (with or without CAN IDs), auto-match against BLF, and send to DBC."""

    request_batch_match = Signal(str, str, bool)  # file_path, sheet_name, use_profile
    send_matched_to_dbc = Signal(list)  # list[ConfirmedSignal]

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._dataset: Optional[BlfDataset] = None
        self._rows: list[MatchRow] = []
        self._src_sheet: str = ""
        self._dark_mode: bool = False
        self._cloud_folder_id: Optional[str] = None
        self._cloud_folder_path: str = ""
        self._cloud_orig_name: str = ""
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # ---- Top Control Bar ----
        ctrl_grp = QGroupBox("항목 엑셀 파일 선택 및 일괄 매칭 / 비교 검증")
        c_lay = QVBoxLayout(ctrl_grp)

        row1 = QHBoxLayout()
        lbl_file = QLabel("항목 파일 (.xlsx / .csv):")
        lbl_file.setToolTip("찾고자 하는 항목 목록(또는 수작업 CAN ID 표)이 정리된 엑셀(.xlsx) 또는 CSV(.csv) 파일입니다.")
        row1.addWidget(lbl_file)
        self.xlsx_edit = QLineEdit()
        self.xlsx_edit.setPlaceholderText("찾을 항목이 정리된 파일을 선택하세요.")
        self.xlsx_edit.setToolTip("찾을 항목이 정리된 .xlsx 또는 .csv 파일 경로가 표시됩니다.")
        btn_browse = QPushButton("찾기")
        btn_browse.setToolTip("찾을 항목이 정리된 .xlsx 또는 .csv 파일을 PC에서 찾아 선택합니다.")
        btn_browse.clicked.connect(self._browse_xlsx)
        btn_gdrive = QPushButton("☁️ 클라우드")
        btn_gdrive.setToolTip("클라우드에서 .xlsx 또는 .csv 파일을 불러옵니다. (결과도 같은 클라우드 폴더에 자동 저장)")
        btn_gdrive.clicked.connect(self._browse_gdrive_xlsx)
        row1.addWidget(self.xlsx_edit, stretch=3)
        row1.addWidget(btn_browse)
        row1.addWidget(btn_gdrive)

        lbl_sheet = QLabel("원본 시트:")
        lbl_sheet.setToolTip("엑셀 파일에 여러 시트가 있을 때, 찾을 항목이 들어 있는 시트를 선택합니다. (CSV는 자동 선택)")
        row1.addWidget(lbl_sheet)
        self.sheet_combo = QComboBox()
        self.sheet_combo.setMinimumWidth(140)
        self.sheet_combo.setToolTip("분석 기준 항목이 들어 있는 엑셀 시트를 선택하세요.")
        row1.addWidget(self.sheet_combo)
        c_lay.addLayout(row1)

        row2 = QHBoxLayout()
        self.chk_profile = QCheckBox("유사 플랫폼(믹스360V EV/HEV) 참고 프로파일 활용 (CAN ID 미기재 시 추정 보조)")
        self.chk_profile.setChecked(True)
        self.chk_profile.setToolTip("유사 차종일 때 체크하면 전동화 전용 ID 패턴을 우선 검증합니다. 완전 신규 차종이면 체크를 해제하세요.")
        row2.addWidget(self.chk_profile)
        row2.addStretch()

        self.btn_run = QPushButton("항목 일괄 CAN ID 탐색 / 비교 실행")
        self.btn_run.setObjectName("PrimaryBtn")
        self.btn_run.setToolTip("엑셀의 모든 항목에 대해 BLF 내 CAN ID를 일괄 탐색하거나 수작업 CAN ID와 1:1 비교합니다.")
        self.btn_run.clicked.connect(self._on_run)
        row2.addWidget(self.btn_run)

        self.btn_export = QPushButton("결과를 엑셀 시트(비교결과_검증)로 저장")
        self.btn_export.setObjectName("SuccessBtn")
        self.btn_export.setEnabled(False)
        self.btn_export.setToolTip("원본 시트는 그대로 유지한 채, 분석 결과를 '비교결과_검증' 새 시트로 저장합니다.")
        self.btn_export.clicked.connect(self._on_export)
        row2.addWidget(self.btn_export)

        self.btn_to_dbc = QPushButton("일치 항목 → 5단계 DBC로 보내기")
        self.btn_to_dbc.setObjectName("AccentBtn")
        self.btn_to_dbc.setEnabled(False)
        self.btn_to_dbc.setToolTip("정확히 일치/자동 검출된 표준 신호를 5단계 DBC 생성 목록으로 바로 전달합니다.")
        self.btn_to_dbc.clicked.connect(self._on_send_to_dbc)
        row2.addWidget(self.btn_to_dbc)
        c_lay.addLayout(row2)

        root.addWidget(ctrl_grp)

        # ---- Summary Badges Bar (4 interactive items with individual tooltips) ----
        sum_row = QHBoxLayout()
        sum_row.setSpacing(8)
        self.summary_lbl = QLabel("1단계에서 BLF를 로드한 뒤, 찾을 항목 파일을 선택해 일괄 매칭을 실행하세요.")
        self.summary_lbl.setObjectName("SummaryLabel")
        sum_row.addWidget(self.summary_lbl)

        self.badge_match = QLabel("일치 항목 : 0건")
        self.badge_match.setObjectName("BadgeMatch")
        self.badge_match.setToolTip(
            "[일치 항목 — 확정 완료]\n"
            "국제 표준(SAE J1939 / OBD-II) 디코딩 또는 자동 상관매칭을 통해\n"
            "CAN ID·바이트 위치·계산식까지 확실하게 찾아낸 항목입니다.\n"
            "→ 바로 '일치 항목 → 5단계 DBC로 보내기' 버튼으로 DBC에 등록할 수 있습니다."
        )

        self.badge_est = QLabel("추정 항목 : 0건")
        self.badge_est.setObjectName("BadgeEst")
        self.badge_est.setToolTip(
            "[추정 항목 — 3·4단계 정밀 확인 필요]\n"
            "제조사 전용(Proprietary) 신호로, BLF 안에서 후보 CAN ID와 움직이는 바이트를 압축한 상태입니다.\n"
            "→ 3단계(후보 탐색)에 기준 CSV/동작 메모를 넣고 4단계에서 그래프 검증 후 DBC에 추가하세요."
        )

        self.badge_static = QLabel("변화 없음 : 0건")
        self.badge_static.setObjectName("BadgeStatic")
        self.badge_static.setToolTip(
            "[변화 없음 — 로그 녹화 중 이벤트 미발생(정상)]\n"
            "해당 CAN ID가 BLF에 존재하지만 녹화 중 고장/스위치 작동 등이 발생하지 않아\n"
            "모든 바이트가 고정값(STATIC)으로 유지된 정상 상태입니다.\n"
            "→ 분석 오류가 아니며, 실제 이벤트가 발생한 로그를 확보하면 확인할 수 있습니다."
        )

        self.badge_miss = QLabel("미검출 : 0건")
        self.badge_miss.setObjectName("BadgeMiss")
        self.badge_miss.setToolTip(
            "[미검출 — BLF 로그 내 해당 CAN ID 없음]\n"
            "엑셀에 기재된 수작업 CAN ID가 현재 BLF 파일의 어떤 채널에서도 발견되지 않은 항목입니다.\n"
            "→ 다른 CAN 채널 로그이거나 차종/사양이 다른지 확인해 주세요."
        )

        for b in (self.badge_match, self.badge_est, self.badge_static, self.badge_miss):
            b.setVisible(False)
            sum_row.addWidget(b)
        sum_row.addStretch()
        root.addLayout(sum_row)

        # ---- Results Table ----
        self.tbl = QTableWidget(0, 11)
        self.tbl.setHorizontalHeaderLabels(
            ["번호", "수작업 CAN ID", "프로그램 분석 CAN ID", "항목", "구분", "감지 채널", "주기(ms)", "1단계 후보 바이트", "2단계 매칭 결과", "일치 유무", "비고"]
        )
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.tbl.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.tbl, stretch=1)

    def set_dataset(self, ds: BlfDataset) -> None:
        self._dataset = ds

    def set_dark_mode(self, dark: bool) -> None:
        self._dark_mode = dark
        if self._rows:
            self._restyle_status_cells()

    def _apply_status_cell_style(self, item: QTableWidgetItem, txt: str) -> None:
        if self._dark_mode:
            if "완전 일치" in txt or "자동 검출" in txt or "자동 추정" in txt:
                item.setBackground(QColor("#064E3B"))
                item.setForeground(QColor("#6EE7B7"))
            elif "일치" in txt or "후보" in txt:
                item.setBackground(QColor("#0C4A6E"))
                item.setForeground(QColor("#7DD3FC"))
            elif "정적" in txt:
                item.setBackground(QColor("#78350F"))
                item.setForeground(QColor("#FDE68A"))
            else:
                item.setBackground(QColor("#7F1D1D"))
                item.setForeground(QColor("#FCA5A5"))
        else:
            if "완전 일치" in txt or "자동 검출" in txt or "자동 추정" in txt:
                item.setBackground(QColor("#ECFDF5"))
                item.setForeground(QColor("#047857"))
            elif "일치" in txt or "후보" in txt:
                item.setBackground(QColor("#F0F9FF"))
                item.setForeground(QColor("#0369A1"))
            elif "정적" in txt:
                item.setBackground(QColor("#FFFBEB"))
                item.setForeground(QColor("#B45309"))
            else:
                item.setBackground(QColor("#FEF2F2"))
                item.setForeground(QColor("#B91C1C"))

    def _restyle_status_cells(self) -> None:
        for r_i in range(self.tbl.rowCount()):
            item = self.tbl.item(r_i, 9)
            if item is not None:
                self._apply_status_cell_style(item, item.text())

    def _browse_xlsx(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "항목 파일 선택", "", "Excel / CSV (*.xlsx *.csv);;All (*.*)")
        if not path:
            return
        self._cloud_folder_id = None
        self._cloud_folder_path = ""
        self._cloud_orig_name = ""
        self._load_item_file(path)

    def _browse_gdrive_xlsx(self) -> None:
        res = open_from_gdrive_with_info(self, extensions=[".xlsx", ".csv"], title="클라우드 — 항목 파일 선택")
        if res:
            path, fid, fpath, orig_name = res
            self._cloud_folder_id = fid
            self._cloud_folder_path = fpath
            self._cloud_orig_name = orig_name
            self._load_item_file(path)

    def _load_item_file(self, path: str) -> None:
        self.xlsx_edit.setText(path)
        self.sheet_combo.clear()
        try:
            for sh in list_excel_sheets(path):
                if sh != "비교결과_검증":
                    self.sheet_combo.addItem(sh)
        except Exception as exc:
            QMessageBox.warning(self, "엑셀 읽기 오류", str(exc))

    def _on_run(self) -> None:
        if self._dataset is None:
            QMessageBox.warning(self, "안내", "먼저 1단계에서 BLF 파일을 전처리해 주세요.")
            return
        path = self.xlsx_edit.text().strip()
        if not path or not os.path.isfile(path):
            self._browse_xlsx()
            path = self.xlsx_edit.text().strip()
            if not path:
                return
        self.request_batch_match.emit(path, self.sheet_combo.currentText(), self.chk_profile.isChecked())

    def populate_results(self, src_sheet: str, rows: list[MatchRow]) -> None:
        self._src_sheet = src_sheet
        self._rows = rows
        self.btn_export.setEnabled(len(rows) > 0)
        self.btn_to_dbc.setEnabled(len(rows) > 0)

        cnt_green = sum(1 for r in rows if ("완전 일치" in r.match_status or "자동 검출" in r.match_status or "자동 추정" in r.match_status))
        cnt_blue = sum(1 for r in rows if ("후보 포착" in r.match_status or "후보 추정" in r.match_status or "후보 압축" in r.match_status))
        cnt_static = sum(1 for r in rows if "정적" in r.match_status)
        cnt_miss = sum(1 for r in rows if "불일치" in r.match_status)
        self.summary_lbl.setText(f"매칭 결과 (총 {len(rows)}건):")
        self.badge_match.setText(f"일치 항목 : {cnt_green}건")
        self.badge_est.setText(f"추정 항목 : {cnt_blue}건")
        self.badge_static.setText(f"변화 없음 : {cnt_static}건")
        self.badge_miss.setText(f"미검출 : {cnt_miss}건")
        for b in (self.badge_match, self.badge_est, self.badge_static, self.badge_miss):
            b.setVisible(True)

        self.tbl.setRowCount(len(rows))
        for r_i, r in enumerate(rows):
            vals = [
                str(r.num),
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
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_i in (0, 1, 2, 4, 5, 6, 9):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c_i == 9:
                    self._apply_status_cell_style(item, txt)
                self.tbl.setItem(r_i, c_i, item)
        self.tbl.resizeColumnsToContents()

    def _on_export(self) -> None:
        import tempfile

        if self._dataset is None or not self._rows:
            return
        path = self.xlsx_edit.text().strip()
        if not path or not os.path.isfile(path):
            return
        try:
            active_fid, active_fpath = get_active_cloud_folder()
            target_fid = self._cloud_folder_id or active_fid
            target_fpath = self._cloud_folder_path or active_fpath
            if target_fid:
                tmp_dir = tempfile.mkdtemp(prefix="canre_xlsx_")
                saved_path = export_match_sheet_to_excel(
                    path,
                    self._dataset.file_path,
                    self._src_sheet,
                    self._dataset,
                    self._rows,
                    out_path=os.path.join(tmp_dir, "result.xlsx"),
                )
                from core.excel_matcher import _clean_blf_display_name

                upload_name = f"{_clean_blf_display_name(self._dataset.file_path)} 분석 결과.xlsx"
                uploaded = upload_result_to_cloud(
                    self,
                    saved_path,
                    filename=upload_name,
                    folder_id=target_fid,
                    folder_path=target_fpath,
                )
                if uploaded:
                    QMessageBox.information(
                        self,
                        "클라우드 저장 완료",
                        f"분석 결과가 클라우드에 별도 파일로 저장되었습니다:\n{uploaded}",
                    )
                    return
            saved_path = export_match_sheet_to_excel(path, self._dataset.file_path, self._src_sheet, self._dataset, self._rows)
            QMessageBox.information(self, "저장 완료", f"분석 결과가 별도 파일로 저장되었습니다:\n{saved_path}")
        except PermissionError:
            QMessageBox.warning(
                self,
                "파일 잠금 오류",
                "엑셀 파일이 현재 Excel에서 열려 있어 저장할 수 없습니다.\nExcel 창을 닫으신 뒤 다시 시도해 주세요.",
            )
        except Exception as exc:
            QMessageBox.critical(self, "저장 오류", str(exc))

    def _on_send_to_dbc(self) -> None:
        if self._dataset is None or not self._rows:
            return
        sigs: list[ConfirmedSignal] = []
        for r in self._rows:
            if not ("완전 일치" in r.match_status or "자동 검출" in r.match_status):
                continue
            # Match known J1939 DBC spec (Korean & English case-insensitive)
            matched_spec = None
            low_name = r.item_name.lower().replace(" ", "")
            for kws, spec in J1939_DBC_SPECS:
                if any(kw in low_name for kw in kws):
                    matched_spec = spec
                    break
            if matched_spec is None:
                continue
            en_name, pgn, sbit, slen, endian, signed, scale, offset, unit = matched_spec
            # Find actual 29-bit arb_id in dataset for this PGN
            sub = self._dataset.summary_df[self._dataset.summary_df["pgn"] == pgn]
            if sub.empty:
                continue
            ch = int(sub["channel"].iloc[0])
            arb_id = int(sub["arb_id"].iloc[0])
            dlc = int(sub["dlc"].iloc[0])
            sigs.append(
                ConfirmedSignal(
                    name=en_name,
                    channel=ch,
                    can_id=f"0x{arb_id:X}",
                    arb_id=arb_id,
                    is_extended=True,
                    dlc=dlc,
                    start_bit=sbit,
                    length_bits=slen,
                    endian=endian,
                    signed=signed,
                    scale=scale,
                    offset=offset,
                    unit=unit,
                    confidence="상",
                    note=f"{r.item_name} (PGN 0x{pgn:X})",
                )
            )
        if not sigs:
            QMessageBox.information(
                self,
                "안내",
                "자동 DBC 스펙이 확정된 표준 일치 항목이 없습니다.\n전용 신호는 2~3단계에서 비트/스케일 보정 후 5단계로 추가해 주세요.",
            )
            return
        self.send_matched_to_dbc.emit(sigs)
