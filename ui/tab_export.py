"""Step 4 Tab: Confirmed signal checklist, live DBC preview, and .dbc / PNG export."""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.dbc_exporter import ConfirmedSignal, generate_dbc_text, save_dbc_file
from core.mcp_bridge import validate_dbc_with_mcp
from ui.widgets.gdrive_dialog import (
    get_active_cloud_folder,
    save_to_gdrive,
    upload_result_to_cloud,
    upload_results_to_cloud,
)
from ui.widgets.plot_widget import save_validation_png


class TabExport(QWidget):
    """Tab 4: Manage confirmed signals, preview DBC, and export .dbc + PNG charts."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._signals: list[ConfirmedSignal] = []
        self._snapshots: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Vertical)
        root.addWidget(splitter)

        # ---- Top: Confirmed Signal Table ----
        top_grp = QGroupBox("확정 신호 목록 (체크된 신호만 .dbc로 출력)")
        top_grp.setToolTip("2단계(일치 항목 전송) 또는 4단계(수동 보정 확정)에서 모아둔 최종 신호 목록입니다. 체크된 항목만 .dbc 파일에 기록됩니다.")
        t_lay = QVBoxLayout(top_grp)
        self.tbl = QTableWidget(0, 10)
        self.tbl.setHorizontalHeaderLabels(
            ["출력", "신호명", "채널", "CAN ID", "StartBit|Len", "Endian", "Signed", "Scale", "Offset", "신뢰도"]
        )
        self.tbl.setAlternatingRowColors(True)
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.itemChanged.connect(self._update_preview)
        t_lay.addWidget(self.tbl)

        btn_row = QHBoxLayout()
        btn_del = QPushButton("선택 행 삭제")
        btn_del.setToolTip("목록에서 선택한 확정 신호를 제거합니다.")
        btn_del.clicked.connect(self._delete_selected)

        btn_mcp_val = QPushButton("MCP DBC 무결성 && 비트 검수")
        btn_mcp_val.setObjectName("AccentBtn")
        btn_mcp_val.setToolTip("canbus-mcp(또는 내장 호환 엔진)로 비트 겹침, DLC 위반, 비트 레이아웃 그리드를 자동 검수합니다.")
        btn_mcp_val.clicked.connect(self._validate_with_mcp)

        btn_png = QPushButton("확정 신호 검증 그래프 PNG 일괄 저장")
        btn_png.setToolTip("체크된 모든 확정 신호의 80%/20% 검증 그래프를 지정 폴더에 한 번에 저장합니다.")
        btn_png.clicked.connect(self._export_all_png)

        btn_dbc = QPushButton("DBC 초안 파일 저장 (.dbc)")
        btn_dbc.setObjectName("PrimaryBtn")
        btn_dbc.setToolTip("체크된 신호를 CANalyzer 및 Vehicle Spy와 호환되는 표준 .dbc 파일로 저장합니다.")
        btn_dbc.clicked.connect(self._export_dbc)

        btn_dbc_gdrive = QPushButton("☁️ 클라우드")
        btn_dbc_gdrive.setToolTip("원하는 클라우드 폴더를 직접 선택해 .dbc 파일을 업로드 저장합니다.")
        btn_dbc_gdrive.clicked.connect(self._export_dbc_gdrive)

        btn_row.addWidget(btn_del)
        btn_row.addStretch()
        btn_row.addWidget(btn_mcp_val)
        btn_row.addWidget(btn_png)
        btn_row.addWidget(btn_dbc)
        btn_row.addWidget(btn_dbc_gdrive)
        t_lay.addLayout(btn_row)

        # ---- Bottom: Live DBC Preview ----
        bot_grp = QGroupBox("DBC 파일 실시간 미리보기 (CANalyzer / Vehicle Spy 호환)")
        bot_grp.setToolTip("위 목록에서 체크된 신호들이 실제 .dbc 텍스트 규격(BO_, SG_, CM_)으로 변환된 미리보기입니다.")
        b_lay = QVBoxLayout(bot_grp)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(QFont("Consolas", 9))
        b_lay.addWidget(self.preview)

        splitter.addWidget(top_grp)
        splitter.addWidget(bot_grp)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 4)

    def add_confirmed_signal(self, sig: ConfirmedSignal, snapshot: dict) -> None:
        self._signals.append(sig)
        self._snapshots.append(snapshot)
        self._rebuild_table()

    def _rebuild_table(self) -> None:
        self.tbl.blockSignals(True)
        self.tbl.setRowCount(len(self._signals))
        for r_i, s in enumerate(self._signals):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked)
            self.tbl.setItem(r_i, 0, chk)

            vals = [
                s.name,
                f"CH{s.channel}",
                s.can_id,
                f"{s.start_bit}|{s.length_bits}",
                "Intel" if s.endian == "intel" else "Motorola",
                "Signed" if s.signed else "Unsigned",
                f"{s.scale:.6g}",
                f"{s.offset:.4g}",
                s.confidence,
            ]
            for c_i, txt in enumerate(vals, start=1):
                item = QTableWidgetItem(txt)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl.setItem(r_i, c_i, item)
        self.tbl.blockSignals(False)
        self._update_preview()

    def _checked_signals(self) -> list[tuple[ConfirmedSignal, dict]]:
        out = []
        for r_i in range(self.tbl.rowCount()):
            item = self.tbl.item(r_i, 0)
            if item and item.checkState() == Qt.CheckState.Checked and r_i < len(self._signals):
                out.append((self._signals[r_i], self._snapshots[r_i]))
        return out

    def _update_preview(self) -> None:
        selected = [s for s, _ in self._checked_signals()]
        if not selected:
            self.preview.setPlainText("// 2단계(일치 항목 전송) 또는 4단계에서 확정된 신호를 추가하면 이곳에 .dbc 초안이 표시됩니다.")
            return
        self.preview.setPlainText(generate_dbc_text(selected))

    def _delete_selected(self) -> None:
        r = self.tbl.currentRow()
        if 0 <= r < len(self._signals):
            self._signals.pop(r)
            self._snapshots.pop(r)
            self._rebuild_table()

    def _validate_with_mcp(self) -> None:
        selected = [s for s, _ in self._checked_signals()]
        if not selected:
            QMessageBox.information(self, "안내", "검수할 확정 신호가 없습니다.")
            return
        dbc_txt = generate_dbc_text(selected)
        report_txt = validate_dbc_with_mcp(dbc_txt)
        QMessageBox.information(self, "MCP DBC 무결성 & 비트 검수 결과", report_txt)

    def _export_dbc(self) -> None:
        import tempfile

        selected = [s for s, _ in self._checked_signals()]
        if not selected:
            QMessageBox.information(self, "안내", "출력할 확정 신호가 없습니다.")
            return
        cloud_fid, cloud_fpath = get_active_cloud_folder()
        if cloud_fid:
            fname, ok = QInputDialog.getText(
                self,
                "클라우드 DBC 저장",
                f"저장 위치: {cloud_fpath}\n\n저장할 DBC 파일명:",
                text="draft_canre.dbc",
            )
            if not ok or not fname.strip():
                return
            fname = fname.strip()
            if not fname.lower().endswith(".dbc"):
                fname += ".dbc"
            tmp_dbc = os.path.join(tempfile.gettempdir(), fname)
            save_dbc_file(selected, tmp_dbc)
            uploaded = upload_result_to_cloud(self, tmp_dbc, filename=fname, folder_id=cloud_fid, folder_path=cloud_fpath)
            if uploaded:
                QMessageBox.information(self, "클라우드 저장 완료", f"DBC 파일이 클라우드에 저장되었습니다:\n{uploaded}")
            return

        path, _ = QFileDialog.getSaveFileName(self, "DBC 파일 저장", "draft_canre.dbc", "CAN Database (*.dbc)")
        if not path:
            return
        save_dbc_file(selected, path)
        QMessageBox.information(self, "저장 완료", f"DBC 파일이 저장되었습니다:\n{path}")

    def _export_dbc_gdrive(self) -> None:
        import tempfile

        selected = [s for s, _ in self._checked_signals()]
        if not selected:
            QMessageBox.information(self, "안내", "출력할 확정 신호가 없습니다.")
            return
        tmp_dbc = os.path.join(tempfile.gettempdir(), "draft_canre_upload.dbc")
        save_dbc_file(selected, tmp_dbc)
        uploaded = save_to_gdrive(self, tmp_dbc, "draft_canre.dbc", title="클라우드 — DBC 파일 저장")
        if uploaded:
            QMessageBox.information(self, "클라우드 저장 완료", f"클라우드에 DBC 파일이 업로드되었습니다:\n{uploaded}")

    def _export_all_png(self) -> None:
        import tempfile

        selected = self._checked_signals()
        if not selected:
            QMessageBox.information(self, "안내", "저장할 확정 신호가 없습니다.")
            return

        cloud_fid, cloud_fpath = get_active_cloud_folder()
        if cloud_fid:
            tmp_dir = tempfile.mkdtemp(prefix="canre_png_")
            paths: list[str] = []
            for sig, snap in selected:
                if snap.get("cand_t") is None or len(snap["cand_t"]) == 0:
                    continue
                out_png = os.path.join(tmp_dir, f"val_{sig.name}_{sig.can_id}.png")
                save_validation_png(
                    out_path=out_png,
                    cand_t=snap["cand_t"],
                    cand_v=snap["cand_v"],
                    cand_label=f"{sig.name} ({sig.can_id})",
                    ref_t=snap.get("ref_t"),
                    ref_v=snap.get("ref_v"),
                    split_t=snap.get("split_t"),
                    title=f"검증 그래프 — {sig.name} ({sig.can_id}, 신뢰도: {sig.confidence})",
                    y_label=sig.unit or sig.name,
                )
                paths.append(out_png)
            if not paths:
                QMessageBox.information(self, "안내", "그래프 데이터가 있는 확정 신호가 없습니다.")
                return
            res = upload_results_to_cloud(self, paths, folder_id=cloud_fid, folder_path=cloud_fpath)
            if res:
                cnt, fpath = res
                QMessageBox.information(self, "클라우드 저장 완료", f"{cnt}개의 검증 그래프 PNG가 클라우드에 저장되었습니다:\n{fpath}")
            return

        folder = QFileDialog.getExistingDirectory(self, "검증 그래프 PNG 저장 폴더 선택")
        if not folder:
            return
        count = 0
        for sig, snap in selected:
            if snap.get("cand_t") is None or len(snap["cand_t"]) == 0:
                continue
            out_png = os.path.join(folder, f"val_{sig.name}_{sig.can_id}.png")
            save_validation_png(
                out_path=out_png,
                cand_t=snap["cand_t"],
                cand_v=snap["cand_v"],
                cand_label=f"{sig.name} ({sig.can_id})",
                ref_t=snap.get("ref_t"),
                ref_v=snap.get("ref_v"),
                split_t=snap.get("split_t"),
                title=f"검증 그래프 — {sig.name} ({sig.can_id}, 신뢰도: {sig.confidence})",
                y_label=sig.unit or sig.name,
            )
            count += 1
        QMessageBox.information(self, "저장 완료", f"{count}개의 검증 그래프 PNG가 저장되었습니다:\n{folder}")

    def get_all_signals(self) -> list[ConfirmedSignal]:
        return list(self._signals)
