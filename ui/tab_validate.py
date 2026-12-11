"""Step 3 Tab: 20% holdout validation and real-time manual parameter tuning."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.blf_engine import BlfDataset
from core.correlate_engine import CandidateResult, evaluate_signal_diagnostics, extract_bit_signal
from core.dbc_exporter import ConfirmedSignal
from ui.widgets.gdrive_dialog import get_active_cloud_folder, upload_result_to_cloud
from ui.widgets.plot_widget import SignalPlotWidget, save_validation_png


class TabValidate(QWidget):
    """Tab 3: Real-time bit/endian/scale/offset manual tuning and 20% holdout validation."""

    signal_confirmed = Signal(object, dict)  # ConfirmedSignal, plot_snapshot dict

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._dataset: Optional[BlfDataset] = None
        self._ref_df: Optional[pd.DataFrame] = None
        self._blocking = False
        self._last_t = np.array([])
        self._last_v = np.array([])
        self._last_split_t: Optional[float] = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter)

        # ---- Left Tuning Panel ----
        left = QWidget()
        left.setMaximumWidth(330)
        l_lay = QVBoxLayout(left)
        l_lay.setContentsMargins(0, 0, 4, 0)

        grp = QGroupBox("실시간 파라미터 수동 보정")
        grp.setToolTip(
            "신호의 비트 위치·길이·바이트 순서·배율(Scale)·영점(Offset)을 직접 미세 조정하는 패널입니다.\n"
            "값을 바꿀 때마다 오른쪽 그래프가 실시간으로 다시 그려집니다."
        )
        form = QFormLayout(grp)

        def _add_form_row(label_text: str, widget: QWidget, tip: str) -> None:
            lbl = QLabel(label_text)
            lbl.setToolTip(tip)
            widget.setToolTip(tip)
            form.addRow(lbl, widget)

        self.name_edit = QLineEdit("VehicleSpeed")
        _add_form_row(
            "신호명:",
            self.name_edit,
            "DBC 파일에 저장될 신호 이름입니다.\n"
            "Vector DBC 규격에 맞게 영문·숫자·밑줄(_) 사용을 권장합니다. (예: VehicleSpeed, MotorRPM)",
        )

        self.unit_edit = QLineEdit("km/h")
        _add_form_row(
            "단위:",
            self.unit_edit,
            "신호의 물리 단위입니다. (예: km/h, rpm, °C, V, A, %)\n"
            "DBC 파일과 검증 그래프 Y축에 그대로 표시됩니다.",
        )

        self.id_combo = QComboBox()
        self.id_combo.currentIndexChanged.connect(self._refresh_plot)
        _add_form_row(
            "채널 / CAN ID:",
            self.id_combo,
            "BLF 로그에서 검증할 CAN 채널(CH0, CH1 등)과 CAN ID(16진수)를 선택합니다.\n"
            "DLC는 해당 메시지의 바이트 길이(보통 8바이트)를 뜻합니다.",
        )

        self.start_bit_spin = QSpinBox()
        self.start_bit_spin.setRange(0, 511)
        self.start_bit_spin.valueChanged.connect(self._refresh_plot)
        _add_form_row(
            "Start Bit:",
            self.start_bit_spin,
            "CAN 데이터(보통 0~63비트) 안에서 이 신호가 시작하는 비트 번호(DBC 표준 기준)입니다.\n"
            "1바이트는 8비트이므로 바이트 0은 0~7, 바이트 1은 8~15에 해당합니다.",
        )

        self.len_spin = QSpinBox()
        self.len_spin.setRange(1, 32)
        self.len_spin.setValue(16)
        self.len_spin.valueChanged.connect(self._refresh_plot)
        _add_form_row(
            "Bit Length:",
            self.len_spin,
            "신호가 차지하는 비트 길이입니다.\n"
            "스위치는 1~2비트, 온도는 보통 8비트(1바이트), 속도·RPM·전압은 주로 12~16비트(2바이트)를 사용합니다.",
        )

        self.endian_combo = QComboBox()
        self.endian_combo.addItem("Intel (Little Endian)", "intel")
        self.endian_combo.addItem("Motorola (Big Endian)", "motorola")
        self.endian_combo.currentIndexChanged.connect(self._refresh_plot)
        _add_form_row(
            "Byte Order:",
            self.endian_combo,
            "2바이트 이상 신호의 숫자 읽기 순서(엔디언)입니다.\n"
            "그래프가 톱니파처럼 뾰족하게 튀면 Intel ↔ Motorola를 전환해 보세요.",
        )

        self.signed_chk = QCheckBox("Signed (부호 있음)")
        self.signed_chk.stateChanged.connect(self._refresh_plot)
        _add_form_row(
            "부호:",
            self.signed_chk,
            "음수(-) 값을 표현하는 신호(배터리 충방전 전류, 영하 온도, 조향각, 음수 토크 등)일 때 체크하세요.\n"
            "0 이상만 가지는 신호(차속, RPM 등)는 체크를 해제(Unsigned)합니다.",
        )

        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setDecimals(6)
        self.scale_spin.setRange(-1e6, 1e6)
        self.scale_spin.setSingleStep(0.01)
        self.scale_spin.setValue(1.0)
        self.scale_spin.valueChanged.connect(self._refresh_plot)
        _add_form_row(
            "Scale:",
            self.scale_spin,
            "원본 정수값에 곱하는 배율입니다. (물리값 = 원본숫자 × Scale + Offset)\n"
            "자동 추정값이 0.039141처럼 애매하면 0.04, 0.05, 0.125 같은 깔끔한 표준 배율로 보정해 보세요.",
        )

        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setDecimals(4)
        self.offset_spin.setRange(-1e6, 1e6)
        self.offset_spin.setSingleStep(1.0)
        self.offset_spin.setValue(0.0)
        self.offset_spin.valueChanged.connect(self._refresh_plot)
        _add_form_row(
            "Offset:",
            self.offset_spin,
            "Scale을 곱한 뒤 더하는 영점 이동값입니다. (물리값 = 원본숫자 × Scale + Offset)\n"
            "예: 정차 시 차속이 0이 되거나, 온도 신호의 -40°C 영점을 맞출 때 사용합니다.",
        )

        self.conf_combo = QComboBox()
        self.conf_combo.addItems(["상", "중", "하"])
        _add_form_row(
            "신뢰도 등급:",
            self.conf_combo,
            "20% 교차 검증 그래프와 물리 타당성 점검 결과를 보고 부여하는 신뢰도 등급(상/중/하)입니다.\n"
            "5단계 DBC 목록과 주석(CM_)에 기록되어 추후 검토에 활용됩니다.",
        )

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("검증 메모 (선택)")
        _add_form_row(
            "비고:",
            self.note_edit,
            "검증 시 참고한 조건이나 메모를 자유롭게 적어두는 칸입니다. (선택 입력)\n"
            "DBC 파일의 신호 설명 주석(CM_)에 함께 저장됩니다.",
        )

        l_lay.addWidget(grp)

        self.btn_confirm = QPushButton("확정 신호 목록에 추가 (→ 5단계 DBC)")
        self.btn_confirm.setObjectName("SuccessBtn")
        self.btn_confirm.setToolTip("현재 보정한 신호를 확정 목록에 등록하고 5단계 DBC 생성 화면으로 이동합니다.")
        self.btn_confirm.clicked.connect(self._on_confirm)
        l_lay.addWidget(self.btn_confirm)

        self.btn_save_png = QPushButton("현재 검증 그래프 PNG 저장")
        self.btn_save_png.setToolTip("현재 파형 비교 그래프를 보고서 첨부용 고해상도 한글 PNG 이미지로 저장합니다.")
        self.btn_save_png.clicked.connect(self._on_save_png)
        l_lay.addWidget(self.btn_save_png)
        l_lay.addStretch()

        # ---- Right Plot & Diagnostics ----
        right = QWidget()
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(4, 0, 0, 0)

        self.plot_widget = SignalPlotWidget("20% 미사용 구간 교차 검증 (실시간 파형)")
        r_lay.addWidget(self.plot_widget, stretch=5)

        diag_grp = QGroupBox("물리 타당성 자동 점검 결과")
        diag_grp.setToolTip("현재 설정된 파라미터로 계산된 값에 음수 차속, 톱니파 튐(엔디언 오류), 비정상 급변이 없는지 자동 점검합니다.")
        d_lay = QVBoxLayout(diag_grp)
        self.diag_label = QLabel("3단계에서 후보를 선택하거나 좌측에서 CAN ID를 선택하면 자동 점검됩니다.")
        self.diag_label.setWordWrap(True)
        d_lay.addWidget(self.diag_label)
        r_lay.addWidget(diag_grp, stretch=1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

    def set_dataset(self, ds: BlfDataset) -> None:
        self._dataset = ds
        self._blocking = True
        self.id_combo.clear()
        for key in sorted(ds.groups.keys()):
            grp = ds.groups[key]
            self.id_combo.addItem(f"CH{grp.channel} : {grp.id_hex} (DLC {grp.dlc})", key)
        self._blocking = False
        self._refresh_plot()

    def load_candidate(self, cand: CandidateResult, ref_df: Optional[pd.DataFrame]) -> None:
        self._ref_df = ref_df
        self._blocking = True
        self.name_edit.setText(cand.target)
        target_key = (cand.channel, cand.arb_id)
        for i in range(self.id_combo.count()):
            if self.id_combo.itemData(i) == target_key:
                self.id_combo.setCurrentIndex(i)
                break
        self.start_bit_spin.setValue(cand.start_bit)
        self.len_spin.setValue(cand.length_bits)
        self.endian_combo.setCurrentIndex(0 if cand.endian == "intel" else 1)
        self.signed_chk.setChecked(cand.signed)
        self.scale_spin.setValue(cand.est_scale)
        self.offset_spin.setValue(cand.est_offset)
        c_idx = self.conf_combo.findText(cand.confidence)
        if c_idx >= 0:
            self.conf_combo.setCurrentIndex(c_idx)
        self._blocking = False
        self._refresh_plot()

    def apply_ai_params(
        self,
        channel: Optional[int],
        can_id: Optional[str],
        start_bit: Optional[int],
        length_bits: Optional[int],
        endian: Optional[str],
        signed: Optional[bool],
        scale: Optional[float],
        offset: Optional[float],
    ) -> None:
        self._blocking = True
        if can_id is not None:
            try:
                arb = int(can_id, 16) if str(can_id).lower().startswith("0x") else int(can_id)
                for i in range(self.id_combo.count()):
                    k = self.id_combo.itemData(i)
                    if k and k[1] == arb and (channel is None or k[0] == channel):
                        self.id_combo.setCurrentIndex(i)
                        break
            except Exception:
                pass
        if start_bit is not None:
            self.start_bit_spin.setValue(start_bit)
        if length_bits is not None:
            self.len_spin.setValue(length_bits)
        if endian in ("intel", "motorola"):
            self.endian_combo.setCurrentIndex(0 if endian == "intel" else 1)
        if signed is not None:
            self.signed_chk.setChecked(signed)
        if scale is not None:
            self.scale_spin.setValue(scale)
        if offset is not None:
            self.offset_spin.setValue(offset)
        self._blocking = False
        self._refresh_plot()

    def _refresh_plot(self) -> None:
        if self._blocking or self._dataset is None:
            return
        key = self.id_combo.currentData()
        if key is None or key not in self._dataset.groups:
            return
        grp = self._dataset.groups[key]
        raw = extract_bit_signal(
            grp.payloads,
            self.start_bit_spin.value(),
            self.len_spin.value(),
            str(self.endian_combo.currentData()),
            self.signed_chk.isChecked(),
        )
        phys = raw * self.scale_spin.value() + self.offset_spin.value()
        self._last_t = grp.timestamps
        self._last_v = phys

        ref_t = self._ref_df["time_s"].to_numpy() if self._ref_df is not None else None
        ref_v = self._ref_df["value"].to_numpy() if self._ref_df is not None else None
        if ref_t is not None and ref_t.size > 1:
            split_t = float(ref_t[0] + 0.8 * (ref_t[-1] - ref_t[0]))
        elif grp.timestamps.size > 1:
            split_t = float(grp.timestamps[0] + 0.8 * (grp.timestamps[-1] - grp.timestamps[0]))
        else:
            split_t = None
        self._last_split_t = split_t

        sig_name = self.name_edit.text().strip() or "Signal"
        self.plot_widget.plot_comparison(
            cand_t=grp.timestamps,
            cand_v=phys,
            cand_label=f"{sig_name} ({grp.id_hex}, bit {self.start_bit_spin.value()}|{self.len_spin.value()})",
            ref_t=ref_t,
            ref_v=ref_v,
            ref_label="기준 신호",
            split_t=split_t,
            title=f"4단계 실시간 보정 & 20% 검증 — {grp.id_hex}",
            y_label=f"{sig_name} ({self.unit_edit.text().strip()})",
        )

        # Diagnostics
        warns = evaluate_signal_diagnostics(grp.timestamps, phys, sig_name)
        vmin, vmax = (float(np.min(phys)), float(np.max(phys))) if phys.size else (0.0, 0.0)
        stats_line = f"물리 범위: {vmin:.3f} ~ {vmax:.3f} {self.unit_edit.text().strip()}"
        if ref_t is not None and ref_v is not None and split_t is not None:
            va_mask = grp.timestamps > split_t
            if int(va_mask.sum()) >= 5:
                y_va = np.interp(grp.timestamps[va_mask], ref_t, ref_v)
                rmse = float(np.sqrt(np.mean((phys[va_mask] - y_va) ** 2)))
                stats_line += f"  |  검증 구간(20%) RMSE: {rmse:.4f}"
        self.diag_label.setText(stats_line + "\n• " + "\n• ".join(warns))

    def _on_confirm(self) -> None:
        if self._dataset is None:
            return
        key = self.id_combo.currentData()
        if key is None or key not in self._dataset.groups:
            return
        grp = self._dataset.groups[key]
        vmin = float(np.min(self._last_v)) if self._last_v.size else 0.0
        vmax = float(np.max(self._last_v)) if self._last_v.size else 0.0
        sig = ConfirmedSignal(
            name=self.name_edit.text().strip() or f"Sig_{grp.arb_id:X}",
            channel=grp.channel,
            can_id=grp.id_hex,
            arb_id=grp.arb_id,
            is_extended=grp.is_extended,
            dlc=grp.dlc,
            start_bit=self.start_bit_spin.value(),
            length_bits=self.len_spin.value(),
            endian=str(self.endian_combo.currentData()),
            signed=self.signed_chk.isChecked(),
            scale=self.scale_spin.value(),
            offset=self.offset_spin.value(),
            unit=self.unit_edit.text().strip(),
            min_val=round(vmin, 4),
            max_val=round(vmax, 4),
            confidence=self.conf_combo.currentText(),
            note=self.note_edit.text().strip(),
        )
        snapshot = {
            "cand_t": self._last_t.copy(),
            "cand_v": self._last_v.copy(),
            "ref_t": self._ref_df["time_s"].to_numpy().copy() if self._ref_df is not None else None,
            "ref_v": self._ref_df["value"].to_numpy().copy() if self._ref_df is not None else None,
            "split_t": self._last_split_t,
        }
        self.signal_confirmed.emit(sig, snapshot)

    def _on_save_png(self) -> None:
        import os
        import tempfile

        if self._last_t.size == 0:
            QMessageBox.information(self, "안내", "저장할 그래프 데이터가 없습니다.")
            return
        sig_label = self.name_edit.text().strip() or "Signal"
        default_name = f"val_{sig_label}.png"
        ref_t = self._ref_df["time_s"].to_numpy() if self._ref_df is not None else None
        ref_v = self._ref_df["value"].to_numpy() if self._ref_df is not None else None

        cloud_fid, cloud_fpath = get_active_cloud_folder()
        if cloud_fid:
            tmp_png = os.path.join(tempfile.gettempdir(), default_name)
            save_validation_png(
                out_path=tmp_png,
                cand_t=self._last_t,
                cand_v=self._last_v,
                cand_label=sig_label,
                ref_t=ref_t,
                ref_v=ref_v,
                split_t=self._last_split_t,
                title=f"검증 그래프 — {sig_label}",
                y_label=self.unit_edit.text().strip() or "Value",
            )
            uploaded = upload_result_to_cloud(self, tmp_png, filename=default_name, folder_id=cloud_fid, folder_path=cloud_fpath)
            if uploaded:
                QMessageBox.information(self, "클라우드 저장 완료", f"검증 그래프가 클라우드에 저장되었습니다:\n{uploaded}")
            return

        path, _ = QFileDialog.getSaveFileName(self, "검증 그래프 PNG 저장", default_name, "PNG (*.png)")
        if not path:
            return
        save_validation_png(
            out_path=path,
            cand_t=self._last_t,
            cand_v=self._last_v,
            cand_label=sig_label,
            ref_t=ref_t,
            ref_v=ref_v,
            split_t=self._last_split_t,
            title=f"검증 그래프 — {sig_label}",
            y_label=self.unit_edit.text().strip() or "Value",
        )
        QMessageBox.information(self, "저장 완료", f"그래프가 저장되었습니다:\n{path}")
