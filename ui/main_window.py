"""Main application window combining the 4-step workflow tabs and Hybrid AI side panel."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ai.ai_assistant import (
    AiRecommendation,
    AiSettings,
    build_analysis_prompt,
    detect_agy_executable,
    install_agy_cli_windows,
    run_ai_analysis,
)
from core.blf_engine import BlfDataset, load_and_preprocess_blf
from core.correlate_engine import CandidateResult, run_candidate_search
from core.dbc_exporter import ConfirmedSignal
from core.excel_matcher import run_batch_excel_match
from core.mcp_bridge import McpAnalysisReport, run_mcp_blf_analysis
from ui.tab_correlate import TabCorrelate
from ui.tab_excel_match import TabExcelMatch
from ui.tab_export import TabExport
from ui.tab_preprocess import TabPreprocess
from ui.tab_validate import TabValidate
from ui.theme import DARK_QSS, LIGHT_QSS
from ui.widgets.gdrive_dialog import (
    clear_active_cloud_folder,
    get_active_cloud_folder,
    launch_cloud_explorer,
    open_from_gdrive,
    upload_result_to_cloud,
)
from ui.widgets.settings_dialog import SettingsDialog
from ui.widgets.workers import TaskWorker


def get_resource_path(rel_path: str) -> str:
    """Resolve resource path for both dev mode and PyInstaller bundled .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, rel_path)


def _settings_file_path() -> str:
    candidates = [
        os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "BlfCanReStudio"),
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ]
    for folder in candidates:
        try:
            os.makedirs(folder, exist_ok=True)
            test_path = os.path.join(folder, "settings.json")
            return test_path
        except OSError:
            continue
    return "settings.json"


STEP_GUIDES = [
    ("1단계 · BLF 불러오기 및 엔진 분석", "좌측에서 ① .blf 파일 선택 → ② Skill / MCP 분석 엔진 체크 → ③ [1단계 BLF 분석 실행]을 누르세요."),
    ("2단계 · 항목 일괄 매칭 (Excel / CSV · 선택)", "찾을 항목 파일(.xlsx / .csv)을 올려 표준 신호는 바로 [5단계 DBC로 보내기] 하고, 전용 신호 후보를 확인하세요. (엑셀이 없으면 '다음 단계 ▶')"),
    ("3단계 · 개별 후보 탐색 & 매칭", "2단계에서 남은 전용 신호를 기준 데이터(표준 신호 · CSV · 시간 구간 표)로 탐색한 뒤, 1번 후보를 선택해 4단계로 보내세요."),
    ("4단계 · 20% 검증 구간 파형 보정 & 확정", "좌측 Start Bit·엔디안·Scale을 미세 조정해 파형을 맞춘 뒤 [확정 신호 목록에 추가 (→ 5단계 DBC)]를 누르세요."),
    ("5단계 · 최종 DBC 생성 & MCP 무결성 검수", "2단계(표준)와 4단계(전용)에서 확정된 신호를 [MCP DBC 무결성 & 비트 검수] 후 [DBC 초안 파일 저장 (.dbc)]으로 저장하세요."),
]


def _run_blf_pipeline(
    blf_path: str,
    selected_channels: Optional[list[int]],
    max_seconds: Optional[float],
    obd_dbc_path: str,
    use_skill: bool,
    use_mcp: bool,
    use_api: bool = False,
    progress_cb=None,
) -> tuple[Optional[BlfDataset], Optional[McpAnalysisReport]]:
    ds: Optional[BlfDataset] = None
    mcp_rep: Optional[McpAnalysisReport] = None

    # Load BLF dataset (always needed for Skill, MCP entropy fallback, or API summary)
    if use_skill or use_mcp or use_api:
        def cb_skill(pct: int, msg: str) -> None:
            if progress_cb:
                scaled = int(pct * 0.55) if use_mcp else pct
                progress_cb(scaled, f"[Skill] {msg}")

        ds = load_and_preprocess_blf(
            blf_path,
            selected_channels=selected_channels,
            max_seconds=max_seconds,
            obd_dbc_path=obd_dbc_path,
            progress_cb=cb_skill,
        )

    if use_mcp:
        def cb_mcp(pct: int, msg: str) -> None:
            if progress_cb:
                scaled = 55 + int(pct * 0.45)
                progress_cb(scaled, f"[MCP] {msg}")

        mcp_rep = run_mcp_blf_analysis(blf_path, dataset=ds, progress_cb=cb_mcp)

    return ds, mcp_rep


class _ChatInputEdit(QTextEdit):
    """QTextEdit where Enter submits and Shift+Enter inserts a newline."""

    submit_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText("\n")
                return
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


def _format_ai_output_readable(text: str) -> str:
    """Format AI output as clean numbered items (1. / 2. / 3.) separated by blank lines."""
    import re

    # Remove JSON code block from visible display (already parsed for Apply button)
    body = re.sub(r"```json\s*[\s\S]*?```", "", text).strip()
    body = re.sub(r"^#{1,6}\s*", "", body, flags=re.MULTILINE)
    body = body.replace("**", "").replace("`", "")

    items: list[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Skip redundant section header lines
        if re.match(r"^(1\.\s*)?핵심\s*판별\s*요약$", line):
            continue
        # Strip leading bullet or existing number to re-number cleanly
        cleaned = re.sub(r"^(?:[-•*]\s+|\d+[.)]\s+)", "", line).strip()
        if cleaned:
            items.append(cleaned)

    if not items:
        return text.strip()
    return "\n\n".join(f"{idx}. {item}" for idx, item in enumerate(items, start=1))


class MainWindow(QMainWindow):
    """BLF CAN Reverse Engineering Studio (Hybrid AI) main desktop window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("BLF CAN Reverse Engineering Studio (Hybrid AI)")
        self.resize(1380, 840)

        self._dataset: Optional[BlfDataset] = None
        self._worker: Optional[TaskWorker] = None
        self._last_ai_rec: Optional[AiRecommendation] = None
        self._ai_settings, self._dark_mode = self._load_settings()

        self._build_toolbar()
        self._build_body()
        self._build_statusbar()
        self._apply_theme()

    # ---------- Settings persistence ----------
    def _load_settings(self) -> tuple[AiSettings, bool]:
        path = _settings_file_path()
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                ai_cfg = AiSettings(
                    mode=data.get("mode", "antigravity_cli"),
                    agy_path=data.get("agy_path", ""),
                    api_provider=data.get("api_provider", "gemini"),
                    gemini_api_key=data.get("gemini_api_key", ""),
                    gemini_model=data.get("gemini_model", "gemini-2.5-flash"),
                )
                return ai_cfg, bool(data.get("dark_mode", False))
            except Exception:
                pass
        return AiSettings(), False

    def _save_settings(self) -> None:
        path = _settings_file_path()
        payload = asdict(self._ai_settings)
        payload["dark_mode"] = self._dark_mode
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _apply_theme(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(DARK_QSS if self._dark_mode else LIGHT_QSS)
        self.tab_correlate.plot_widget.set_dark_mode(self._dark_mode)
        self.tab_validate.plot_widget.set_dark_mode(self._dark_mode)
        self.tab_excel.set_dark_mode(self._dark_mode)

    # ---------- UI Construction ----------
    def _build_toolbar(self) -> None:
        tb = QToolBar("메인 툴바")
        tb.setMovable(False)
        self.addToolBar(tb)

        btn_open = QPushButton("BLF 열기")
        btn_open.setToolTip("Vector .blf 자동차 CAN 로그 파일을 바로 열어 1단계 분석을 시작합니다.")
        btn_open.clicked.connect(self._toolbar_open_blf)
        tb.addWidget(btn_open)

        btn_gdrive = QPushButton("☁️ 클라우드")
        btn_gdrive.setToolTip("클라우드에서 .blf 파일을 바로 열어 1단계 분석을 시작합니다. (결과 파일도 불러온 클라우드 폴더에 자동 저장)")
        btn_gdrive.clicked.connect(self._toolbar_open_gdrive_blf)
        tb.addWidget(btn_gdrive)

        btn_save = QPushButton("프로젝트 저장")
        btn_save.setToolTip("현재 작업 중인 BLF 경로, 주행 메모, 확정된 신호 목록을 JSON 파일로 백업합니다.")
        btn_save.clicked.connect(self._save_project)
        tb.addWidget(btn_save)

        btn_cfg = QPushButton("환경설정")
        btn_cfg.setToolTip("AI 정밀 분석 연동 방식(Antigravity CLI / Gemini API 키 / 클립보드 복사)과 화면 테마를 설정합니다.")
        btn_cfg.clicked.connect(self._open_settings)
        tb.addWidget(btn_cfg)

        spacer = QWidget()
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding, spacer.sizePolicy().verticalPolicy().Preferred)
        tb.addWidget(spacer)

        self.btn_toggle_ai = QPushButton("AI 도우미 패널")
        self.btn_toggle_ai.setToolTip("우측의 [AI 정밀 분석 도우미] 패널을 펼치거나 접어 작업 화면을 넓힙니다.")
        self.btn_toggle_ai.setCheckable(True)
        self.btn_toggle_ai.setChecked(True)
        self.btn_toggle_ai.toggled.connect(self._toggle_ai_panel)
        tb.addWidget(self.btn_toggle_ai)

    def _build_body(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer_lay = QVBoxLayout(central)
        outer_lay.setContentsMargins(6, 6, 6, 6)
        outer_lay.setSpacing(6)

        # ---- Beginner-Friendly Step Guide Banner + Prev/Next Wizard Buttons ----
        guide_bar = QFrame()
        guide_bar.setObjectName("GuideBanner")
        gb_lay = QHBoxLayout(guide_bar)
        gb_lay.setContentsMargins(12, 7, 10, 7)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(2)
        self.lbl_guide_title = QLabel()
        self.lbl_guide_title.setObjectName("GuideTitle")
        self.lbl_guide_desc = QLabel()
        self.lbl_guide_desc.setObjectName("GuideDesc")
        txt_col.addWidget(self.lbl_guide_title)
        txt_col.addWidget(self.lbl_guide_desc)
        gb_lay.addLayout(txt_col, stretch=1)

        self.btn_prev_step = QPushButton("◀ 이전 단계")
        self.btn_prev_step.setObjectName("NavBtn")
        self.btn_prev_step.setToolTip("이전 작업 단계 탭으로 이동합니다.")
        self.btn_prev_step.clicked.connect(self._go_prev_step)

        self.btn_next_step = QPushButton("다음 단계 ▶")
        self.btn_next_step.setObjectName("NavBtn")
        self.btn_next_step.setToolTip("현재 단계를 확인한 뒤 다음 작업 단계 탭으로 이동합니다.")
        self.btn_next_step.clicked.connect(self._go_next_step)

        gb_lay.addWidget(self.btn_prev_step)
        gb_lay.addWidget(self.btn_next_step)
        outer_lay.addWidget(guide_bar)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        outer_lay.addWidget(self.main_splitter, stretch=1)

        # ---- 5-Step Tabs ----
        self.tabs = QTabWidget()
        self.tab_preprocess = TabPreprocess()
        self.tab_correlate = TabCorrelate()
        self.tab_validate = TabValidate()
        self.tab_export = TabExport()
        self.tab_excel = TabExcelMatch()

        self.tabs.addTab(self.tab_preprocess, "1. BLF 전처리 (Skill/MCP)")
        self.tabs.addTab(self.tab_excel, "2. 항목 일괄 매칭 (Excel/CSV)")
        self.tabs.addTab(self.tab_correlate, "3. 후보 탐색 && 매칭")
        self.tabs.addTab(self.tab_validate, "4. 20% 검증 && 수동 보정")
        self.tabs.addTab(self.tab_export, "5. DBC 생성")

        self.tabs.setTabToolTip(0, "1단계: BLF 파일을 열고 Skill / MCP 엔진으로 표준 신호·후보·멀티패킷을 분석합니다.")
        self.tabs.setTabToolTip(1, "2단계: 항목 목록 파일(.xlsx/.csv)을 불러와 CAN ID를 일괄 매칭하고 표준 신호는 바로 5단계 DBC로 보냅니다.")
        self.tabs.setTabToolTip(2, "3단계: 기준 신호(J1939·CSV·구간표)와 비교해 전용 신호의 정확한 비트·엔디안·스케일 후보를 찾습니다.")
        self.tabs.setTabToolTip(3, "4단계: 비트·엔디안·스케일을 실시간 보정하며 20% 검증 구간 파형을 확인하고 확정 목록에 추가합니다.")
        self.tabs.setTabToolTip(4, "5단계: 확정된 신호를 MCP로 무결성 검수하고 .dbc 파일 및 PNG 그래프를 저장합니다.")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._on_tab_changed(0)

        # Place CloudExplorer launcher button on the top-right corner of the tab bar (just left of AI header box)
        corner_wrap = QWidget()
        cw_lay = QHBoxLayout(corner_wrap)
        cw_lay.setContentsMargins(4, 2, 6, 4)
        cw_lay.setSpacing(0)
        self.btn_cloud_explorer = QPushButton("☁️ 클라우드")
        self.btn_cloud_explorer.setToolTip("구글 클라우드 파일 관리 탐색기(CloudExplorer.exe)를 실행합니다.")
        self.btn_cloud_explorer.setStyleSheet(
            "QPushButton { background-color: #0E7490; color: #FFFFFF; border: 1px solid #38BDF8; "
            "border-radius: 4px; padding: 4px 10px; font-weight: 700; font-size: 9pt; }"
            "QPushButton:hover { background-color: #0284C7; }"
        )
        self.btn_cloud_explorer.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_cloud_explorer.clicked.connect(self._open_cloud_explorer)
        cw_lay.addWidget(self.btn_cloud_explorer)
        self.tabs.setCornerWidget(corner_wrap, Qt.Corner.TopRightCorner)

        # Connect tab signals
        self.tab_preprocess.request_load_blf.connect(self._start_load_blf)
        self.tab_correlate.request_search.connect(self._start_candidate_search)
        self.tab_correlate.send_to_validate.connect(self._open_in_validate)
        self.tab_validate.signal_confirmed.connect(self._on_signal_confirmed)
        self.tab_excel.request_batch_match.connect(self._start_batch_excel_match)
        self.tab_excel.send_matched_to_dbc.connect(self._on_excel_signals_to_dbc)

        # ---- Right Collapsible AI Panel ----
        self.ai_panel = QFrame()
        self.ai_panel.setObjectName("AiPanel")
        self.ai_panel.setMinimumWidth(290)
        self.ai_panel.setMaximumWidth(420)
        ai_lay = QVBoxLayout(self.ai_panel)
        ai_lay.setContentsMargins(0, 0, 0, 0)
        ai_lay.setSpacing(0)

        hdr = QLabel("AI 정밀 분석 도우미")
        hdr.setObjectName("AiHeader")
        hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ai_lay.addWidget(hdr)

        inner = QWidget()
        in_lay = QVBoxLayout(inner)
        in_lay.setContentsMargins(10, 10, 10, 10)
        in_lay.setSpacing(8)

        self.memo_edit = _ChatInputEdit()
        self.memo_edit.setPlaceholderText("질문이나 주행 메모 입력 (Enter: 실행 / Shift+Enter: 줄바꿈)")
        self.memo_edit.setMaximumHeight(95)
        self.memo_edit.submit_requested.connect(self._start_ai_analysis)
        in_lay.addWidget(self.memo_edit)

        ai_btn_row = QHBoxLayout()
        ai_btn_row.setSpacing(6)
        self.btn_ai_run = QPushButton("AI 정밀 분석 요청")
        self.btn_ai_run.setObjectName("AccentBtn")
        self.btn_ai_run.setToolTip("원시 BLF 대신 요약표·후보 통계·주행 메모만 AI에 보내 오탐 여부와 추천 파라미터를 판별받습니다.")
        self.btn_ai_run.clicked.connect(self._start_ai_analysis)
        self.btn_ai_clear = QPushButton("내용 지우기")
        self.btn_ai_clear.setToolTip("질문 입력창과 AI 판별 결과 내용을 모두 지웁니다.")
        self.btn_ai_clear.clicked.connect(self._clear_ai_panel)
        ai_btn_row.addWidget(self.btn_ai_run, stretch=3)
        ai_btn_row.addWidget(self.btn_ai_clear, stretch=1)
        in_lay.addLayout(ai_btn_row)

        in_lay.addWidget(QLabel("AI 판별 결과:"))
        self.ai_output = QTextEdit()
        self.ai_output.setReadOnly(True)
        self.ai_output.setPlaceholderText("후보 해석이 애매할 때 [AI 정밀 분석 요청]을 누르면 물리 타당성 검토와 오탐 경고가 이곳에 표시됩니다.")
        in_lay.addWidget(self.ai_output, stretch=1)

        self.btn_apply_ai = QPushButton("추천 파라미터 4단계에 적용")
        self.btn_apply_ai.setEnabled(False)
        self.btn_apply_ai.setToolTip("AI가 제안한 CAN ID·비트·엔디안·스케일 값을 4단계 수동 보정 화면에 한 번에 입력합니다.")
        self.btn_apply_ai.clicked.connect(self._apply_ai_recommendation)
        in_lay.addWidget(self.btn_apply_ai)

        ai_lay.addWidget(inner, stretch=1)

        self.main_splitter.addWidget(self.tabs)
        self.main_splitter.addWidget(self.ai_panel)
        self.main_splitter.setStretchFactor(0, 4)
        self.main_splitter.setStretchFactor(1, 1)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.lbl_status = QLabel("상태: 준비 완료")
        self.lbl_file_info = QLabel("로드된 BLF: 없음")
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setValue(0)

        sb.addWidget(self.lbl_status, stretch=2)
        sb.addWidget(self.lbl_file_info, stretch=2)
        sb.addPermanentWidget(self.progress)

    def _update_ai_badge(self) -> None:
        if not hasattr(self, "ai_mode_badge"):
            return
        prov_names = {"gemini": "Gemini", "claude": "Claude", "openai": "OpenAI"}
        prov = prov_names.get((self._ai_settings.api_provider or "gemini").lower(), "API")
        labels = {
            "antigravity_cli": "연동 모드: Antigravity CLI (추가 비용 없음)",
            "gemini_api": f"연동 모드: {prov} API ({self._ai_settings.gemini_model})",
            "api": f"연동 모드: {prov} API ({self._ai_settings.gemini_model})",
            "clipboard": "연동 모드: 프롬프트 클립보드 자동 복사",
        }
        self.ai_mode_badge.setText(labels.get(self._ai_settings.mode, self._ai_settings.mode))

    # ---------- Toolbar / Panel Handlers ----------
    def _open_cloud_explorer(self) -> None:
        if launch_cloud_explorer(self):
            self.lbl_status.setText("상태: 클라우드 탐색기(CloudExplorer.exe) 실행됨")

    def _toolbar_open_blf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "BLF 파일 열기", "", "Vector BLF (*.blf);;All (*.*)")
        if path:
            clear_active_cloud_folder()
            self.tabs.setCurrentIndex(0)
            self.tab_preprocess.set_blf_path(path)
            self.tab_preprocess._emit_load()

    def _toolbar_open_gdrive_blf(self) -> None:
        path = open_from_gdrive(self, extensions=[".blf"], title="클라우드 — BLF 파일 열기")
        if path:
            self.tabs.setCurrentIndex(0)
            self.tab_preprocess.set_blf_path(path)
            self.tab_preprocess._emit_load()

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self._ai_settings, self._dark_mode, self)
        if dlg.exec():
            self._ai_settings, self._dark_mode = dlg.get_values()
            self._save_settings()
            self._update_ai_badge()
            self._apply_theme()

    def _toggle_ai_panel(self, checked: bool) -> None:
        self.ai_panel.setVisible(checked)

    def _save_project(self) -> None:
        import tempfile

        sigs = self.tab_export.get_all_signals()
        data = {
            "blf_path": self._dataset.file_path if self._dataset else "",
            "driving_memo": self.memo_edit.toPlainText(),
            "confirmed_signals": [asdict(s) for s in sigs],
        }
        cloud_fid, cloud_fpath = get_active_cloud_folder()
        if cloud_fid:
            fname, ok = QInputDialog.getText(
                self,
                "클라우드 프로젝트 저장",
                f"저장 위치: {cloud_fpath}\n\n저장할 파일명:",
                text="canre_project.json",
            )
            if not ok or not fname.strip():
                return
            fname = fname.strip()
            if not fname.lower().endswith(".json"):
                fname += ".json"
            tmp_path = os.path.join(tempfile.gettempdir(), fname)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            uploaded = upload_result_to_cloud(self, tmp_path, filename=fname, folder_id=cloud_fid, folder_path=cloud_fpath)
            if uploaded:
                self.lbl_status.setText(f"상태: 클라우드 저장 완료 ({fname})")
                QMessageBox.information(self, "클라우드 저장 완료", f"프로젝트가 클라우드에 저장되었습니다:\n{uploaded}")
            return

        path, _ = QFileDialog.getSaveFileName(self, "프로젝트 저장", "canre_project.json", "JSON (*.json)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.lbl_status.setText(f"상태: 프로젝트 저장 완료 ({os.path.basename(path)})")

    # ---------- Async Worker Helpers ----------
    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self.tab_preprocess.btn_run.setEnabled(not busy)
        self.tab_correlate.btn_search.setEnabled(not busy)
        self.tab_excel.btn_run.setEnabled(not busy)
        self.btn_ai_run.setEnabled(not busy)
        if msg:
            self.lbl_status.setText(f"상태: {msg}")

    def _on_tab_changed(self, idx: int) -> None:
        if 0 <= idx < len(STEP_GUIDES):
            t, d = STEP_GUIDES[idx]
            self.lbl_guide_title.setText(t)
            self.lbl_guide_desc.setText(d)
        self.btn_prev_step.setEnabled(idx > 0)
        self.btn_next_step.setEnabled(idx < self.tabs.count() - 1)

    def _go_prev_step(self) -> None:
        i = self.tabs.currentIndex()
        if i > 0:
            self.tabs.setCurrentIndex(i - 1)

    def _go_next_step(self) -> None:
        i = self.tabs.currentIndex()
        if i < self.tabs.count() - 1:
            self.tabs.setCurrentIndex(i + 1)

    def _start_load_blf(
        self,
        blf_path: str,
        channels: list[int],
        max_seconds: Optional[float],
        use_skill: bool = True,
        use_mcp: bool = True,
        use_api: bool = False,
    ) -> None:
        if self._worker and self._worker.isRunning():
            return
        obd_dbc = get_resource_path(os.path.join("assets", "obd2-dbc", "OBD-v4.4.dbc"))
        modes = [m for m, on in (("Skill", use_skill), ("MCP", use_mcp), ("API", use_api)) if on]
        mode_lbl = " + ".join(modes) if modes else "Skill"
        self._set_busy(True, f"BLF 분석 실행 중 ({mode_lbl})...")
        self.progress.setValue(0)

        self._worker = TaskWorker(
            _run_blf_pipeline,
            blf_path,
            channels or None,
            max_seconds,
            obd_dbc,
            use_skill,
            use_mcp,
            use_api,
            pass_progress=True,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_blf_loaded)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(pct)
        self.lbl_status.setText(f"상태: {msg}")

    def _on_blf_loaded(self, payload) -> None:
        if isinstance(payload, tuple):
            ds, mcp_rep = payload
        else:
            ds, mcp_rep = payload, None

        if ds is not None:
            self._dataset = ds
            self.tab_preprocess.populate_dataset(ds)
            self.tab_correlate.set_dataset(ds)
            self.tab_validate.set_dataset(ds)
            self.tab_excel.set_dataset(ds)
            ch_str = ", ".join(f"CH{c}" for c in ds.channels)
            self.lbl_file_info.setText(f"로드됨: {os.path.basename(ds.file_path)} ({ds.total_frames:,} frames | {ch_str})")

        self.tab_preprocess.populate_mcp_report(mcp_rep)
        self.progress.setValue(100)
        extra = f" · MCP 멀티패킷 {mcp_rep.multipacket_count}건" if mcp_rep else ""
        dur = f"{ds.duration_s:.1f}초" if ds else ""
        self._set_busy(False, f"1단계 분석 완료 ({dur}{extra})")

    def _start_candidate_search(self, params: dict) -> None:
        if self._dataset is None or (self._worker and self._worker.isRunning()):
            return
        self._set_busy(True, "후보 비트필드 상관분석 실행 중...")
        self.progress.setValue(0)

        self._worker = TaskWorker(
            run_candidate_search,
            self._dataset,
            params["ref_df"],
            params["target_name"],
            include_aligned_8_16=params["include_aligned"],
            include_unaligned_10_14=params["include_unaligned"],
            min_abs_r=params["min_abs_r"],
            pass_progress=True,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_search_finished)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_search_finished(self, candidates: list[CandidateResult]) -> None:
        self.tab_correlate.populate_candidates(candidates)
        self.progress.setValue(100)
        self._set_busy(False, f"후보 탐색 완료 ({len(candidates)}개 후보 검출)")

    def _open_in_validate(self, cand: CandidateResult, ref_df) -> None:
        self.tab_validate.load_candidate(cand, ref_df)
        self.tabs.setCurrentIndex(3)
        self.lbl_status.setText(f"상태: 4단계 검증 화면으로 이동 ({cand.can_id})")

    def _on_signal_confirmed(self, sig: ConfirmedSignal, snapshot: dict) -> None:
        self.tab_export.add_confirmed_signal(sig, snapshot)
        self.tabs.setCurrentIndex(4)
        self.lbl_status.setText(f"상태: 확정 신호 추가됨 ({sig.name} / {sig.can_id})")

    def _on_excel_signals_to_dbc(self, signals: list) -> None:
        for sig in signals:
            self.tab_export.add_confirmed_signal(sig, {})
        self.tabs.setCurrentIndex(4)
        self.lbl_status.setText(f"상태: 2단계 일치 항목 {len(signals)}개를 5단계 DBC 목록으로 전달했습니다.")

    def _start_batch_excel_match(self, xlsx_path: str, sheet_name: str, use_profile: bool) -> None:
        if self._dataset is None or (self._worker and self._worker.isRunning()):
            return
        self._set_busy(True, "엑셀 항목 일괄 CAN ID 매칭 중...")
        self.progress.setValue(0)
        self._worker = TaskWorker(
            run_batch_excel_match,
            self._dataset,
            xlsx_path,
            sheet_name=sheet_name or None,
            use_platform_profile=use_profile,
            pass_progress=True,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_batch_match_finished)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_batch_match_finished(self, payload: tuple) -> None:
        src_sheet, rows = payload
        self.tab_excel.populate_results(src_sheet, rows)
        item_names = [getattr(r, "item_name", "").strip() for r in rows if getattr(r, "item_name", "").strip()]
        if item_names:
            self.tab_correlate.set_target_items(item_names)
        self.progress.setValue(100)
        self._set_busy(False, f"항목 일괄 매칭 완료 ({len(rows)}건 · 3단계 목표 신호 목록 자동 반영)")

    def _start_ai_analysis(self) -> None:
        if self._worker and self._worker.isRunning():
            return
        cands = self.tab_correlate.get_candidates()
        target = self.tab_correlate.get_target_name()
        memo = self.memo_edit.toPlainText()
        blf_note = ""
        if self._dataset:
            blf_note = f"{os.path.basename(self._dataset.file_path)}, {self._dataset.total_frames:,} frames, {self._dataset.duration_s:.1f}s, CH={self._dataset.channels}"
            if not self._dataset.standard_df.empty:
                std_lines = []
                for (sig, unit), sub in self._dataset.standard_df.groupby(["signal", "unit"]):
                    std_lines.append(
                        f"  - {sig}: min={sub['value'].min():.2f}, mean={sub['value'].mean():.2f}, max={sub['value'].max():.2f} {unit}"
                    )
                blf_note += "\n[1단계 표준 디코딩 요약]\n" + "\n".join(std_lines[:25])

        prompt = build_analysis_prompt(target, memo, cands, blf_note)
        if self._ai_settings.mode == "clipboard":
            QApplication.clipboard().setText(prompt)
            rec = run_ai_analysis(self._ai_settings, prompt)
            self._on_ai_finished(rec)
            return

        if self._ai_settings.mode == "antigravity_cli" and not detect_agy_executable(self._ai_settings.agy_path):
            ans = QMessageBox.question(
                self,
                "Antigravity CLI 미설치",
                "Antigravity CLI 프로그램이 설치되어 있지 않습니다.\n\n제가 다운로드 받아 설치할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.ai_output.setPlainText(
                    "⏳ Antigravity CLI(agy)를 다운로드하여 설치 중입니다...\n"
                    "설치가 완료될 때까지 잠시만 기다려 주세요."
                )
                self._set_busy(True, "Antigravity CLI 설치 중...")
                self.progress.setRange(0, 0)
                self._worker = TaskWorker(install_agy_cli_windows, pass_progress=True)
                self._worker.progress.connect(self._on_progress)
                self._worker.finished_ok.connect(self._on_agy_install_finished)
                self._worker.failed.connect(self._on_worker_error)
                self._worker.start()
            else:
                self.ai_output.setPlainText(
                    "Antigravity CLI 프로그램이 설치되어 있지 않습니다.\n"
                    "상단 [환경설정]에서 외부 AI API 키 또는 프롬프트 클립보드 자동 복사 모드로 전환해 사용하실 수 있습니다."
                )
                self.lbl_status.setText("상태: Antigravity CLI 미설치")
            return

        self.ai_output.setPlainText("AI가 분석 중입니다.")
        self._set_busy(True, "AI 정밀 분석 요청 중...")
        self.progress.setRange(0, 0)  # indeterminate spinner
        self._worker = TaskWorker(run_ai_analysis, self._ai_settings, prompt)
        self._worker.finished_ok.connect(self._on_ai_finished)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_agy_install_finished(self, agy_path: str) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self._ai_settings.agy_path = agy_path
        self._save_settings()
        self._set_busy(False, "Antigravity CLI 설치 완료")
        self.ai_output.setPlainText(
            f"✅ Antigravity CLI 설치가 완료되었습니다!\n"
            f"설치 경로: {agy_path}\n\n"
            f"이제 [AI 정밀 분석 요청] 버튼을 눌러 바로 사용하실 수 있습니다.\n"
            f"(최초 1회 Google 로그인이 필요하면 터미널에서 `agy`를 실행해 로그인해 주세요.)"
        )
        QMessageBox.information(
            self,
            "설치 완료",
            f"Antigravity CLI 설치가 완료되었습니다!\n\n경로: {agy_path}\n이제 [AI 정밀 분석 요청]을 바로 사용하실 수 있습니다.",
        )

    def _clear_ai_panel(self) -> None:
        self.memo_edit.clear()
        self.ai_output.clear()
        self._last_ai_rec = None
        self.btn_apply_ai.setEnabled(False)
        self.memo_edit.setFocus()

    def _on_ai_finished(self, rec: AiRecommendation) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self._last_ai_rec = rec
        self.ai_output.setPlainText(_format_ai_output_readable(rec.raw_text))
        valid_id = bool(rec.can_id) and rec.can_id.lower() not in ("0x0", "0x000")
        has_params = valid_id and rec.start_bit is not None
        self.btn_apply_ai.setEnabled(has_params)
        self._set_busy(False, "AI 정밀 분석 완료")

    def _apply_ai_recommendation(self) -> None:
        if self._last_ai_rec is None:
            return
        r = self._last_ai_rec
        self.tab_validate.apply_ai_params(
            channel=r.channel,
            can_id=r.can_id,
            start_bit=r.start_bit,
            length_bits=r.length_bits,
            endian=r.endian,
            signed=r.signed,
            scale=r.scale,
            offset=r.offset,
        )
        self.tabs.setCurrentIndex(3)
        self.lbl_status.setText(f"상태: AI 추천 파라미터 4단계 적용 완료 ({r.can_id})")

    def _on_worker_error(self, err_text: str) -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._set_busy(False, "오류 발생")
        QMessageBox.critical(self, "작업 오류", err_text)
