"""Step 2 Tab: Reference matching, candidate bit-field search, and time-series overlay."""
from __future__ import annotations

import os
from typing import Optional

import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.blf_engine import BlfDataset
from core.correlate_engine import CandidateResult, build_reference_from_segments, extract_bit_signal
from ui.widgets.gdrive_dialog import open_from_gdrive
from ui.widgets.plot_widget import SignalPlotWidget


class TabCorrelate(QWidget):
    """Tab 2: Search candidate signals against CSV, decoded J1939/OBD2 signal, or manual time table."""

    request_search = Signal(dict)  # search parameters dict
    send_to_validate = Signal(object, object)  # CandidateResult, ref_df

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._dataset: Optional[BlfDataset] = None
        self._candidates: list[CandidateResult] = []
        self._current_ref_df: Optional[pd.DataFrame] = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter)

        # ---- Left Control Panel ----
        left = QWidget()
        left.setMaximumWidth(320)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 4, 0)

        grp_tgt = QGroupBox("찾을 채널 항목")
        grp_tgt.setToolTip("BLF 로그에서 찾아내고자 하는 채널 항목의 이름(라벨)을 지정합니다.")
        t_lay = QVBoxLayout(grp_tgt)
        self.target_combo = QComboBox()
        self.target_combo.setEditable(True)
        self.target_combo.addItems(
            ["VehicleSpeed", "EngineRPM", "BatteryTemp", "CoolantTemp", "BatteryVoltage", "SOC", "AccelPedal"]
        )
        self.target_combo.setToolTip("찾고 싶은 목표 신호 이름을 선택하거나 직접 입력하세요.")
        t_lay.addWidget(self.target_combo)
        left_lay.addWidget(grp_tgt)

        grp_ref = QGroupBox("기준 데이터 입력")
        grp_ref.setToolTip("BLF 내 미지 신호와 비교할 '정답 기준선'을 3가지 방법 중 하나로 선택합니다.")
        r_lay = QVBoxLayout(grp_ref)
        self.ref_btn_grp = QButtonGroup(self)
        self.rb_std = QRadioButton("1단계 표준 신호 (J1939/OBD-II)")
        self.rb_std.setToolTip("1단계에서 자동 추출된 J1939/OBD-II 신호를 기준으로 타 채널의 미지 CAN ID를 찾습니다.")
        self.rb_csv = QRadioButton("기준 CSV 불러오기 (time_s, value)")
        self.rb_csv.setToolTip("GPS 속도계나 외부 계측기에서 저장한 CSV 파일(time_s, value 컬럼)을 기준으로 매칭합니다.")
        self.rb_seg = QRadioButton("시간 구간 표 직접 입력")
        self.rb_seg.setToolTip("기준 파일이 없을 때 아래 표에 구간별 대략적인 값(예: 0~60초 0, 60~120초 60)을 입력해 간이 곡선을 생성합니다.")
        self.rb_std.setChecked(True)
        for rb in (self.rb_std, self.rb_csv, self.rb_seg):
            self.ref_btn_grp.addButton(rb)
            r_lay.addWidget(rb)

        # Standard signal dropdown
        self.std_sig_combo = QComboBox()
        self.std_sig_combo.setPlaceholderText("찾은 채널 항목")
        self.std_sig_combo.setToolTip("1단계에서 자동 해석된 표준 신호 중 기준선으로 삼을 신호를 고릅니다.")
        r_lay.addWidget(self.std_sig_combo)

        # CSV file picker
        row_csv = QHBoxLayout()
        self.csv_edit = QLineEdit()
        self.csv_edit.setPlaceholderText("ref_sample.csv")
        self.csv_edit.setToolTip("기준 CSV 파일(time_s, value 컬럼 포함) 경로가 표시됩니다.")
        self.btn_csv = QPushButton("찾기")
        self.btn_csv.setToolTip("외부 계측기·GPS 등에서 기록한 기준 CSV 파일을 선택합니다.")
        self.btn_csv.clicked.connect(self._browse_csv)
        self.btn_csv_gdrive = QPushButton("☁️ 클라우드")
        self.btn_csv_gdrive.setStyleSheet("padding: 4px 7px;")
        self.btn_csv_gdrive.setToolTip("클라우드에서 기준 CSV 파일을 선택합니다.")
        self.btn_csv_gdrive.clicked.connect(self._browse_gdrive_csv)
        row_csv.addWidget(self.csv_edit)
        row_csv.addWidget(self.btn_csv)
        row_csv.addWidget(self.btn_csv_gdrive)
        r_lay.addLayout(row_csv)

        # Time segment mini-table
        self.seg_table = QTableWidget(3, 3)
        self.seg_table.setHorizontalHeaderLabels(["시작(s)", "종료(s)", "기준값"])
        self.seg_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.seg_table.setMaximumHeight(125)
        self.seg_table.setToolTip("기준 파일이 없을 때 시간대별 대략적인 계기판/동작 값을 직접 입력하는 표입니다.")
        defaults = [("0", "60", "0"), ("60", "120", "60"), ("120", "180", "40")]
        for r_i, (s, e, v) in enumerate(defaults):
            self.seg_table.setItem(r_i, 0, QTableWidgetItem(s))
            self.seg_table.setItem(r_i, 1, QTableWidgetItem(e))
            self.seg_table.setItem(r_i, 2, QTableWidgetItem(v))
        r_lay.addWidget(self.seg_table)

        seg_btns = QHBoxLayout()
        self.btn_seg_add = QPushButton("+ 구간 추가")
        self.btn_seg_add.setToolTip("시간 구간 표에 새 행을 추가합니다.")
        self.btn_seg_add.clicked.connect(self._add_seg_row)
        self.btn_seg_del = QPushButton("- 행 삭제")
        self.btn_seg_del.setToolTip("시간 구간 표에서 선택한 행을 삭제합니다.")
        self.btn_seg_del.clicked.connect(self._del_seg_row)
        seg_btns.addWidget(self.btn_seg_add)
        seg_btns.addWidget(self.btn_seg_del)
        r_lay.addLayout(seg_btns)
        left_lay.addWidget(grp_ref)

        for rb in (self.rb_std, self.rb_csv, self.rb_seg):
            rb.toggled.connect(self._update_ref_mode_ui)
        self._update_ref_mode_ui()

        grp_opt = QGroupBox("탐색 옵션")
        grp_opt.setToolTip("CAN 데이터에서 비트 후보를 스캔하는 범위와 상관계수 기준을 설정합니다.")
        o_lay = QVBoxLayout(grp_opt)
        self.chk_aligned = QCheckBox("8/16-bit 바이트 정렬 탐색")
        self.chk_aligned.setChecked(True)
        self.chk_aligned.setToolTip("가장 흔한 1바이트(8비트) 및 2바이트(16비트) 정렬 신호를 빠르게 탐색합니다.")
        self.chk_unaligned = QCheckBox("10~14-bit 비정렬 정밀 탐색")
        self.chk_unaligned.setChecked(True)
        self.chk_unaligned.setToolTip("실차 CAN에 자주 쓰이는 10·12·14비트 비정렬 신호까지 정밀 탐색합니다.")
        o_lay.addWidget(self.chk_aligned)
        o_lay.addWidget(self.chk_unaligned)

        row_r = QHBoxLayout()
        lbl_min_r = QLabel("최소 |r| 임계값:")
        lbl_min_r.setToolTip("기준 데이터와 모양이 얼마나 비슷한지(상관계수 절대값 |r|, 최대 1.0) 걸러내는 최소 기준입니다.\n후보가 안 나오면 0.50으로 낮춰 보세요.")
        row_r.addWidget(lbl_min_r)
        self.min_r_spin = QDoubleSpinBox()
        self.min_r_spin.setRange(0.30, 0.99)
        self.min_r_spin.setSingleStep(0.05)
        self.min_r_spin.setValue(0.65)
        self.min_r_spin.setToolTip("상관계수 절대값(|r|)이 이 값 이상인 후보만 표시합니다. 후보가 0개면 0.50으로 낮춰 보세요.")
        row_r.addWidget(self.min_r_spin)
        o_lay.addLayout(row_r)
        left_lay.addWidget(grp_opt)

        self.btn_search = QPushButton("후보 탐색 실행")
        self.btn_search.setObjectName("PrimaryBtn")
        self.btn_search.setToolTip("선택한 기준 데이터와 움직임이 가장 비슷한 CAN ID·비트 후보를 자동 탐색합니다.")
        self.btn_search.clicked.connect(self._on_search_clicked)
        left_lay.addWidget(self.btn_search)

        self.btn_to_val = QPushButton("선택 후보 → 4단계 검증/보정")
        self.btn_to_val.setObjectName("AccentBtn")
        self.btn_to_val.setToolTip("표에서 클릭한 후보 행의 파라미터를 4단계 수동 보정 화면으로 넘깁니다.")
        self.btn_to_val.clicked.connect(self._on_send_validate)
        left_lay.addWidget(self.btn_to_val)
        left_lay.addStretch()

        # ---- Right Split (Top Table + Bottom Plot) ----
        right_split = QSplitter(Qt.Orientation.Vertical)

        tbl_box = QGroupBox("상관계수(|r|) 상위 후보 목록")
        tb_lay = QVBoxLayout(tbl_box)
        self.tbl_cand = QTableWidget(0, 10)
        self.tbl_cand.setHorizontalHeaderLabels(
            ["채널", "CAN ID", "Start Bit", "Length", "Endian", "Signed", "|r| Train", "|r| Holdout", "RMSE", "신뢰도"]
        )
        self.tbl_cand.setAlternatingRowColors(True)
        self.tbl_cand.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl_cand.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_cand.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_cand.itemSelectionChanged.connect(self._on_row_selected)
        tb_lay.addWidget(self.tbl_cand)

        plot_box = QGroupBox("기준 신호 vs 선택 후보 시계열 비교 (학습 80% / 검증 20%)")
        pb_lay = QVBoxLayout(plot_box)
        self.plot_widget = SignalPlotWidget("후보를 선택하면 비교 파형이 표시됩니다")
        pb_lay.addWidget(self.plot_widget)

        right_split.addWidget(tbl_box)
        right_split.addWidget(plot_box)
        right_split.setStretchFactor(0, 4)
        right_split.setStretchFactor(1, 5)

        splitter.addWidget(left)
        splitter.addWidget(right_split)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

    def set_dataset(self, ds: BlfDataset) -> None:
        self._dataset = ds
        self.std_sig_combo.clear()
        if not ds.standard_df.empty:
            varying: list[tuple[str, str]] = []
            constant: list[tuple[str, str]] = []
            for sig in ds.standard_df["signal"].unique():
                sig_str = str(sig)
                disp = sig_str.split("_", 1)[1] if "_" in sig_str else sig_str
                sub = ds.standard_df[ds.standard_df["signal"] == sig]
                if sub["value"].std() > 1e-6:
                    varying.append((f"{disp} (변동 있음)", sig_str))
                else:
                    constant.append((f"{disp} (일정값)", sig_str))
            for label, raw_sig in varying + constant:
                self.std_sig_combo.addItem(label, raw_sig)
            self.rb_std.setChecked(True)
        else:
            self.rb_csv.setChecked(True)

    def set_target_items(self, item_names: list[str]) -> None:
        """Populate target signal dropdown with items loaded in Step 2 plus default presets."""
        defaults = ["VehicleSpeed", "EngineRPM", "BatteryTemp", "CoolantTemp", "BatteryVoltage", "SOC", "AccelPedal"]
        merged: list[str] = []
        seen: set[str] = set()
        for name in item_names + defaults:
            clean = str(name).strip()
            if not clean or clean in ("출력 항목", "항목", "신호명"):
                continue
            if clean not in seen:
                seen.add(clean)
                merged.append(clean)
        cur = self.target_combo.currentText().strip()
        self.target_combo.clear()
        self.target_combo.addItems(merged)
        if cur and cur in merged:
            self.target_combo.setCurrentText(cur)
        elif merged:
            self.target_combo.setCurrentIndex(0)

    def _update_ref_mode_ui(self) -> None:
        is_std = self.rb_std.isChecked()
        is_csv = self.rb_csv.isChecked()
        is_seg = self.rb_seg.isChecked()
        self.std_sig_combo.setEnabled(is_std)
        self.csv_edit.setEnabled(is_csv)
        self.btn_csv.setEnabled(is_csv)
        self.btn_csv_gdrive.setEnabled(is_csv)
        self.seg_table.setEnabled(is_seg)
        self.btn_seg_add.setEnabled(is_seg)
        self.btn_seg_del.setEnabled(is_seg)

    def _browse_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "기준 CSV 선택", "", "CSV (*.csv);;All (*.*)")
        if path:
            self.csv_edit.setText(path)
            self.rb_csv.setChecked(True)

    def _browse_gdrive_csv(self) -> None:
        path = open_from_gdrive(self, extensions=[".csv"], title="클라우드 — 기준 CSV 선택")
        if path:
            self.csv_edit.setText(path)
            self.rb_csv.setChecked(True)

    def _add_seg_row(self) -> None:
        r = self.seg_table.rowCount()
        self.seg_table.insertRow(r)
        for c, txt in enumerate(["0", "60", "0"]):
            self.seg_table.setItem(r, c, QTableWidgetItem(txt))

    def _del_seg_row(self) -> None:
        r = self.seg_table.currentRow()
        if r >= 0:
            self.seg_table.removeRow(r)

    def _build_ref_df(self) -> pd.DataFrame:
        if self.rb_std.isChecked():
            if self._dataset is None or self._dataset.standard_df.empty:
                raise ValueError("1단계에서 추출된 표준 신호가 없습니다. 기준 CSV나 시간 구간 표를 사용해 주세요.")
            sig = self.std_sig_combo.currentData()
            sub = self._dataset.standard_df[self._dataset.standard_df["signal"] == sig][["time_s", "value"]].copy()
            if sub["value"].std() < 1e-9:
                raise ValueError(f"선택한 표준 신호 '{sig}'는 로그 전체에서 값이 일정합니다(변동 없음). 다른 신호나 기준 CSV를 선택해 주세요.")
            return sub
        if self.rb_csv.isChecked():
            path = self.csv_edit.text().strip()
            if not path or not os.path.isfile(path):
                raise ValueError("유효한 기준 CSV 파일을 선택해 주세요.")
            return pd.read_csv(path)

        # Manual time segments
        segs = []
        for r in range(self.seg_table.rowCount()):
            try:
                s = float(self.seg_table.item(r, 0).text())
                e = float(self.seg_table.item(r, 1).text())
                v = float(self.seg_table.item(r, 2).text())
                segs.append((s, e, v))
            except Exception:
                continue
        return build_reference_from_segments(segs)

    def _on_search_clicked(self) -> None:
        if self._dataset is None:
            QMessageBox.warning(self, "안내", "먼저 1단계에서 BLF 파일을 전처리해 주세요.")
            return
        try:
            ref_df = self._build_ref_df()
        except Exception as exc:
            QMessageBox.warning(self, "기준 데이터 오류", str(exc))
            return

        self._current_ref_df = ref_df
        self.request_search.emit(
            {
                "ref_df": ref_df,
                "target_name": self.target_combo.currentText().strip() or "TargetSignal",
                "include_aligned": self.chk_aligned.isChecked(),
                "include_unaligned": self.chk_unaligned.isChecked(),
                "min_abs_r": float(self.min_r_spin.value()),
            }
        )

    def populate_candidates(self, candidates: list[CandidateResult]) -> None:
        self._candidates = candidates
        self.tbl_cand.setRowCount(len(candidates))
        badge_colors = {
            "상": QColor("#059669"),
            "중": QColor("#0284C7"),
            "하": QColor("#DC2626"),
        }
        for r_i, c in enumerate(candidates):
            vals = [
                f"CH{c.channel}",
                c.can_id,
                str(c.start_bit),
                str(c.length_bits),
                "Intel" if c.endian == "intel" else "Motorola",
                "Signed" if c.signed else "Unsigned",
                f"{c.r_train:.4f}",
                f"{c.r_holdout:.4f}",
                f"{c.rmse_holdout:.3f}",
                c.confidence,
            ]
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c_i == 9:
                    item.setForeground(QColor("#FFFFFF"))
                    item.setBackground(badge_colors.get(c.confidence, QColor("#64748B")))
                self.tbl_cand.setItem(r_i, c_i, item)

        if candidates:
            self.tbl_cand.selectRow(0)
        else:
            self.plot_widget.clear_plot()

    def _on_row_selected(self) -> None:
        row = self.tbl_cand.currentRow()
        if row < 0 or row >= len(self._candidates) or self._dataset is None or self._current_ref_df is None:
            return
        c = self._candidates[row]
        grp = self._dataset.groups.get((c.channel, c.arb_id))
        if grp is None:
            return

        raw = extract_bit_signal(grp.payloads, c.start_bit, c.length_bits, c.endian, c.signed)
        phys = raw * c.est_scale + c.est_offset
        ref_t = self._current_ref_df["time_s"].to_numpy()
        ref_v = self._current_ref_df["value"].to_numpy()
        split_t = float(ref_t[0] + 0.8 * (ref_t[-1] - ref_t[0]))

        self.plot_widget.plot_comparison(
            cand_t=grp.timestamps,
            cand_v=phys,
            cand_label=f"후보 CH{c.channel}:{c.can_id} (bit {c.start_bit}|{c.length_bits})",
            ref_t=ref_t,
            ref_v=ref_v,
            ref_label=f"기준 ({c.target})",
            split_t=split_t,
            title=f"기준 신호 vs 선택 후보 ({c.can_id}) 시계열 비교",
            y_label=c.target,
        )

    def _on_send_validate(self) -> None:
        row = self.tbl_cand.currentRow()
        if row < 0 or row >= len(self._candidates):
            QMessageBox.information(self, "안내", "3단계로 보낼 후보 행을 먼저 선택해 주세요.")
            return
        self.send_to_validate.emit(self._candidates[row], self._current_ref_df)

    def get_candidates(self) -> list[CandidateResult]:
        return self._candidates

    def get_target_name(self) -> str:
        return self.target_combo.currentText().strip() or "TargetSignal"
