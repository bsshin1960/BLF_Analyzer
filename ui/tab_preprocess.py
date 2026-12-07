"""Step 1 Tab: Beginner-friendly BLF loading with selectable Skill & MCP analysis engines."""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.blf_engine import BlfDataset, scan_blf_channels
from core.mcp_bridge import McpAnalysisReport


def _make_step_card(num: str, title: str, tooltip: str) -> tuple[QFrame, QVBoxLayout]:
    """Create a white card with a bold blue circular number badge and bold blue title."""
    card = QFrame()
    card.setStyleSheet(
        "QFrame#StepCard { background-color: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 6px; }"
    )
    card.setObjectName("StepCard")
    card.setToolTip(tooltip)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(10, 10, 10, 10)
    lay.setSpacing(8)

    hdr_row = QHBoxLayout()
    hdr_row.setContentsMargins(0, 0, 0, 2)
    hdr_row.setSpacing(7)

    badge = QLabel(num)
    badge.setFixedSize(22, 22)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    badge.setStyleSheet(
        "background-color: #0066FF; color: #FFFFFF; border-radius: 11px; "
        "font-weight: 900; font-size: 10pt; border: none;"
    )
    lbl_title = QLabel(title)
    lbl_title.setStyleSheet(
        "color: #0056D6; font-weight: 800; font-size: 10.5pt; background-color: transparent; border: none;"
    )
    hdr_row.addWidget(badge)
    hdr_row.addWidget(lbl_title)
    hdr_row.addStretch()
    lay.addLayout(hdr_row)
    return card, lay


def _make_kpi_card(title: str, tooltip: str, value: str = "-") -> tuple[QFrame, QLabel]:
    card = QFrame()
    card.setObjectName("KpiCard")
    card.setToolTip(tooltip)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(8, 6, 8, 6)
    lbl_t = QLabel(title)
    lbl_t.setStyleSheet("color: #64748B; font-size: 8.5pt; font-weight: 600;")
    lbl_v = QLabel(value)
    lbl_v.setStyleSheet("color: #0D2137; font-size: 13pt; font-weight: 700;")
    lay.addWidget(lbl_t)
    lay.addWidget(lbl_v)
    return card, lbl_v


class TabPreprocess(QWidget):
    """Tab 1: Select BLF file, choose Skill and/or MCP engines, and inspect decoded + candidate + MCP results."""

    # path, channels, max_seconds, use_skill, use_mcp, use_api
    request_load_blf = Signal(str, list, object, bool, bool, bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._channel_checks: dict[int, QCheckBox] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter)

        # ---- Left Beginner-Friendly Step Cards ----
        left = QWidget()
        left.setMaximumWidth(360)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(8)

        # Card 1: BLF file
        grp_file, f_lay = _make_step_card(
            "1",
            "BLF 파일 선택",
            "분석할 자동차 CAN 로그 파일(.blf)을 선택하는 영역입니다.",
        )
        row_f = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Vector .blf 파일을 선택하세요")
        self.path_edit.setToolTip("분석할 자동차 CAN 로그 파일(.blf) 경로가 표시됩니다.")
        btn_browse = QPushButton("파일 찾기")
        btn_browse.setToolTip("내 PC에서 분석할 .blf 파일을 찾아 선택합니다.")
        btn_browse.clicked.connect(self._browse_file)
        row_f.addWidget(self.path_edit)
        row_f.addWidget(btn_browse)
        f_lay.addLayout(row_f)
        left_lay.addWidget(grp_file)

        # Card 2: Engine selection (Skill / MCP / API)
        grp_eng, e_lay = _make_step_card(
            "2",
            "분석 엔진 선택 (Skill/MCP/API)",
            "BLF 파일을 해석할 분석 엔진을 선택합니다.\n"
            "• Skill 엔진: J1939/OBD-II 표준 신호 분리 및 노이즈(정적/카운터/CRC) 제거\n"
            "• MCP 정밀: 8바이트 초과 장문 멀티패킷 재조립, 버스 건전성·엔트로피 정밀 진단\n"
            "• API 엔진: AI API 기반 보조 분석 선택",
        )
        e_row = QHBoxLayout()
        e_row.setSpacing(10)

        self.chk_skill = QCheckBox("Skill 엔진")
        self.chk_skill.setChecked(True)
        self.chk_skill.setToolTip(
            "J1939 표준 31종 및 OBD-II 신호를 자동 디코딩하고,\n"
            "정적·카운터·CRC 바이트를 제거해 2~5단계 분석을 준비합니다. (약 4초)"
        )
        self.chk_mcp = QCheckBox("MCP 정밀")
        self.chk_mcp.setChecked(True)
        self.chk_mcp.setToolTip(
            "J1939 멀티패킷(8바이트 초과 장문), 버스 건전성(에러·부하),\n"
            "미지 프레임 엔트로피 구조를 추가로 정밀 분석합니다. (약 10~15초 추가)"
        )
        self.chk_api = QCheckBox("API 엔진")
        self.chk_api.setChecked(False)
        self.chk_api.setToolTip(
            "AI API(Gemini 등) 연동 엔진을 선택해 함께 사용합니다."
        )
        e_row.addWidget(self.chk_skill)
        e_row.addWidget(self.chk_mcp)
        e_row.addWidget(self.chk_api)
        e_row.addStretch()
        e_lay.addLayout(e_row)

        eng_hint = QLabel("※ 원하는 분석 엔진(Skill / MCP / API)을 자유롭게 선택해 실행할 수 있습니다.")
        eng_hint.setStyleSheet("color: #475569; font-size: 8.2pt; background-color: transparent;")
        eng_hint.setWordWrap(True)
        eng_hint.setToolTip("기본값은 Skill 엔진 + MCP 정밀이며, 필요 시 API 엔진을 추가로 선택할 수 있습니다.")
        e_lay.addWidget(eng_hint)
        left_lay.addWidget(grp_eng)

        # Card 3: Channel & time options
        grp_ch, self.ch_lay = _make_step_card(
            "3",
            "채널 및 시간 옵션 (선택)",
            "특정 CAN 채널만 골라 분석하거나, 초대용량 BLF 파일의 앞부분 시간만 빠르게 미리 분석할 때 사용합니다.\n"
            "잘 모르실 때는 기본값(전체 채널, 전체 로드) 그대로 두시면 됩니다.",
        )
        self.ch_hint = QLabel("BLF 파일을 선택하면 채널 목록이 자동 표시됩니다.")
        self.ch_hint.setStyleSheet("color: #64748B; font-size: 8.3pt; background-color: transparent;")
        self.ch_hint.setWordWrap(True)
        self.ch_hint.setToolTip("BLF 파일에 기록된 CAN 채널(CH0, CH1, CH2 등)이 자동으로 감지되어 체크박스로 표시됩니다.")
        self.ch_lay.addWidget(self.ch_hint)

        row_t = QHBoxLayout()
        lbl_max_sec = QLabel("최대 분석 시간(초):")
        lbl_max_sec.setStyleSheet("background-color: transparent;")
        lbl_max_sec.setToolTip(
            "BLF 파일의 처음부터 몇 초까지만 읽을지 지정합니다.\n"
            "0(전체 로드)으로 두면 파일 전체를 빠짐없이 분석합니다."
        )
        row_t.addWidget(lbl_max_sec)
        self.max_sec_spin = QSpinBox()
        self.max_sec_spin.setRange(0, 86400)
        self.max_sec_spin.setValue(0)
        self.max_sec_spin.setSpecialValueText("전체 로드")
        self.max_sec_spin.setToolTip(
            "0(전체 로드)이면 BLF 전체를 분석합니다.\n"
            "수백만 프레임의 초대용량 파일은 180~300초로 먼저 빠르게 탐색할 수 있습니다."
        )
        row_t.addWidget(self.max_sec_spin)
        self.ch_lay.addLayout(row_t)
        left_lay.addWidget(grp_ch)

        self.btn_run = QPushButton("▶  1단계 BLF 분석 실행")
        self.btn_run.setObjectName("PrimaryBtn")
        self.btn_run.setToolTip("선택한 분석 엔진(Skill / MCP)으로 BLF 파일을 분석합니다.")
        self.btn_run.clicked.connect(self._emit_load)
        left_lay.addWidget(self.btn_run)
        left_lay.addStretch()

        # ---- Right Results Panel ----
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(4, 0, 0, 0)

        kpi_row = QHBoxLayout()
        c1, self.kpi_frames = _make_kpi_card("총 프레임 수", "BLF 파일에서 읽은 전체 CAN 메시지 개수입니다.")
        c2, self.kpi_std = _make_kpi_card("표준 디코딩 (J1939/OBD2)", "별도 역분석 없이 바로 해석된 국제 표준 신호 개수입니다.")
        c3, self.kpi_cand = _make_kpi_card("유력 후보 바이트 (Skill)", "정적·카운터·CRC를 제거하고 남은 역분석 대상 바이트 수입니다.")
        c4, self.kpi_mcp = _make_kpi_card("MCP 멀티패킷 / 상태", "canbus-mcp로 재조립된 J1939 장문 멀티패킷 및 버스 상태입니다.")
        for c in (c1, c2, c3, c4):
            kpi_row.addWidget(c)
        right_lay.addLayout(kpi_row)

        self.res_tabs = QTabWidget()

        # Tab A: Standard decoded signals FIRST (most intuitive for beginners!)
        self.tbl_std = QTableWidget(0, 7)
        self.tbl_std.setHorizontalHeaderLabels(
            ["프로토콜", "채널", "CAN ID / PGN", "신호명", "최솟값", "최댓값", "단위"]
        )
        self.tbl_std.setAlternatingRowColors(True)
        self.tbl_std.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_std.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_std.setToolTip("J1939(31종) 및 OBD-II 표준으로 즉시 해석된 물리값 목록입니다.")
        self.res_tabs.addTab(self.tbl_std, "표준 디코딩 신호 (J1939 / OBD-II)")

        # Tab B: Proprietary candidate IDs (Skill)
        self.tbl_cand = QTableWidget(0, 9)
        self.tbl_cand.setHorizontalHeaderLabels(
            ["채널", "CAN ID", "프로토콜", "DLC", "프레임 수", "주기(ms)", "후보 바이트", "제거(정적/카운터/CRC)", "권장 탐색 대상"]
        )
        self.tbl_cand.setAlternatingRowColors(True)
        self.tbl_cand.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_cand.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_cand.setToolTip("Skill 엔진이 정적/카운터/체크섬을 제거한 뒤 추려낸 역분석 유력 후보 ID 목록입니다.")
        self.res_tabs.addTab(self.tbl_cand, "역분석 유력 후보 ID (Skill)")

        # Tab C: MCP Detailed Results (Multipacket + Bus Health + Entropy)
        mcp_tab = QWidget()
        mcp_lay = QVBoxLayout(mcp_tab)
        mcp_lay.setContentsMargins(6, 6, 6, 6)

        self.mcp_status_lbl = QLabel("MCP 정밀 엔진을 체크하고 [1단계 BLF 분석 실행]을 누르면 멀티패킷·버스건전성·엔트로피 분석 결과가 표시됩니다.")
        self.mcp_status_lbl.setStyleSheet("color: #0E7490; font-weight: 600;")
        self.mcp_status_lbl.setWordWrap(True)
        mcp_lay.addWidget(self.mcp_status_lbl)

        mcp_split = QSplitter(Qt.Orientation.Vertical)
        self.tbl_mcp_mp = QTableWidget(0, 6)
        self.tbl_mcp_mp.setHorizontalHeaderLabels(["채널", "대상 PGN", "송신 주소", "길이(B)", "재조립 페이로드 (Hex)", "전송 방식"])
        self.tbl_mcp_mp.setAlternatingRowColors(True)
        self.tbl_mcp_mp.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_mcp_mp.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_mcp_mp.setToolTip("J1939 BAM/CMDT 멀티패킷(8바이트 초과 장문 메시지) 재조립 결과입니다.")

        self.tbl_mcp_re = QTableWidget(0, 4)
        self.tbl_mcp_re.setHorizontalHeaderLabels(["CAN ID", "프레임 수", "평균 엔트로피", "바이트별 신호 역할 / 경계 추정"])
        self.tbl_mcp_re.setAlternatingRowColors(True)
        self.tbl_mcp_re.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_mcp_re.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_mcp_re.setToolTip("MCP 엔진이 계산한 미문서화 ID의 Shannon 엔트로피 및 바이트 역할 추정 결과입니다.")

        mcp_split.addWidget(self.tbl_mcp_mp)
        mcp_split.addWidget(self.tbl_mcp_re)
        mcp_lay.addWidget(mcp_split)

        self.res_tabs.addTab(mcp_tab, "MCP 정밀 분석 (멀티패킷 · 엔트로피)")

        right_lay.addWidget(self.res_tabs)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

    def set_blf_path(self, path: str) -> None:
        self.path_edit.setText(path)
        if os.path.isfile(path):
            try:
                chs = scan_blf_channels(path)
                self._populate_channels(chs)
            except Exception:
                pass

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "BLF 파일 열기", "", "Vector BLF (*.blf);;All (*.*)")
        if path:
            self.set_blf_path(path)

    def _populate_channels(self, channels: list[int]) -> None:
        for chk in self._channel_checks.values():
            self.ch_lay.removeWidget(chk)
            chk.deleteLater()
        self._channel_checks.clear()
        self.ch_hint.setVisible(False)
        for ch in channels:
            chk = QCheckBox(f"Channel {ch} (CH{ch})")
            chk.setChecked(True)
            chk.setToolTip(f"CAN 채널 {ch}의 프레임을 분석에 포함합니다.")
            self.ch_lay.insertWidget(1, chk)
            self._channel_checks[ch] = chk

    def _emit_load(self) -> None:
        if not self.chk_skill.isChecked() and not self.chk_mcp.isChecked() and not self.chk_api.isChecked():
            QMessageBox.warning(self, "엔진 선택 필요", "Skill, MCP, API 엔진 중 최소 1개 이상을 선택해 주세요.")
            return
        path = self.path_edit.text().strip()
        if not path or not os.path.isfile(path):
            self._browse_file()
            path = self.path_edit.text().strip()
            if not path:
                return
        selected = [ch for ch, chk in self._channel_checks.items() if chk.isChecked()]
        max_sec = self.max_sec_spin.value()
        self.request_load_blf.emit(
            path,
            selected,
            float(max_sec) if max_sec > 0 else None,
            self.chk_skill.isChecked(),
            self.chk_mcp.isChecked(),
            self.chk_api.isChecked(),
        )

    def populate_dataset(self, ds: BlfDataset) -> None:
        if not self._channel_checks:
            self._populate_channels(ds.channels)

        self.kpi_frames.setText(f"{ds.total_frames:,}")
        std_cnt = int(ds.standard_df["signal"].nunique()) if not ds.standard_df.empty else 0
        self.kpi_std.setText(f"{std_cnt}종")
        cand_bytes = int(
            len(ds.summary_df[(ds.summary_df["protocol"] == "PROPRIETARY") & (ds.summary_df["byte_class"] == "CANDIDATE")])
        )
        self.kpi_cand.setText(f"{cand_bytes}개")

        # Populate standard decoded signals table
        self.tbl_std.setRowCount(0)
        if not ds.standard_df.empty:
            std_groups = list(ds.standard_df.groupby(["protocol", "channel", "can_id", "pgn", "signal", "unit"]))
            self.tbl_std.setRowCount(len(std_groups))
            for r_i, ((proto, ch, cid, pgn, sig, unit), sub) in enumerate(std_groups):
                id_pgn = f"{cid} (PGN {pgn})" if pgn != "" else cid
                vals = [str(proto), f"CH{ch}", id_pgn, str(sig), f"{sub['value'].min():.2f}", f"{sub['value'].max():.2f}", str(unit)]
                for c_i, txt in enumerate(vals):
                    item = QTableWidgetItem(txt)
                    if c_i in (0, 1, 4, 5, 6):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.tbl_std.setItem(r_i, c_i, item)

        # Populate candidate IDs table
        df = ds.summary_df
        self.tbl_cand.setRowCount(0)
        if not df.empty:
            grp_rows = []
            for (ch, can_id), sub in df.groupby(["channel", "can_id"]):
                proto = sub["protocol"].iloc[0]
                dlc = int(sub["dlc"].iloc[0])
                fcnt = int(sub["frame_count"].iloc[0])
                pms = float(sub["period_ms"].iloc[0])
                c_bytes = sub[sub["byte_class"] == "CANDIDATE"]["byte_idx"].tolist()
                rm_cnt = int((sub["byte_class"] != "CANDIDATE").sum())
                if proto != "PROPRIETARY":
                    hint = "표준 프로토콜"
                elif pms <= 100.0:
                    hint = "빠른 동적 신호 (차속/RPM)"
                else:
                    hint = "느린 상태/열 신호 (온도/SOC)"
                grp_rows.append((ch, can_id, proto, dlc, fcnt, pms, c_bytes, rm_cnt, hint))

            grp_rows.sort(key=lambda r: (r[2] != "PROPRIETARY", -len(r[6]), r[5]))
            self.tbl_cand.setRowCount(len(grp_rows))
            for r_i, row in enumerate(grp_rows):
                vals = [
                    f"CH{row[0]}", row[1], row[2], str(row[3]), f"{row[4]:,}", f"{row[5]:.1f}",
                    ",".join(f"B{b}" for b in row[6]) if row[6] else "-", f"{row[7]}개", row[8],
                ]
                for c_i, txt in enumerate(vals):
                    item = QTableWidgetItem(txt)
                    if c_i in (0, 3, 5, 7):
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.tbl_cand.setItem(r_i, c_i, item)

    def populate_mcp_report(self, report: Optional[McpAnalysisReport]) -> None:
        if report is None:
            self.kpi_mcp.setText("미실행")
            return
        self.kpi_mcp.setText(f"멀티패킷 {report.multipacket_count}건")
        self.mcp_status_lbl.setText(f"[{report.engine_source}] {report.bus_health_summary}")

        self.tbl_mcp_mp.setRowCount(len(report.multipacket_rows))
        for r_i, row in enumerate(report.multipacket_rows):
            vals = [
                str(row.get("channel", "-")),
                str(row.get("pgn", "-")),
                str(row.get("src", "-")),
                str(row.get("length", "-")),
                str(row.get("payload_hex", "")),
                str(row.get("note", "")),
            ]
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_i in (0, 2, 3, 5):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_mcp_mp.setItem(r_i, c_i, item)

        self.tbl_mcp_re.setRowCount(len(report.unknown_frame_rows))
        for r_i, row in enumerate(report.unknown_frame_rows):
            vals = [
                str(row.get("can_id", "-")),
                str(row.get("frames", "-")),
                str(row.get("entropy", "-")),
                str(row.get("layout", "")),
            ]
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_i in (0, 1, 2):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_mcp_re.setItem(r_i, c_i, item)
