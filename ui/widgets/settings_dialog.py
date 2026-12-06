"""Settings dialog for Hybrid AI backend and UI theme configuration."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ai.ai_assistant import AiSettings, detect_agy_executable


class SettingsDialog(QDialog):
    """Modal dialog for configuring AI channel (Antigravity CLI / Gemini API / Clipboard) and Theme."""

    def __init__(self, ai_settings: AiSettings, dark_mode: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("환경설정 (AI 연동 및 테마)")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)

        # AI Backend Group
        ai_group = QGroupBox("하이브리드 AI 정밀 분석 연동 설정 (방식 2)")
        form = QFormLayout(ai_group)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("통로 B (기본): 내 PC Antigravity CLI (agy) — 추가 비용 없음", "antigravity_cli")
        self.mode_combo.addItem("통로 A (선택): Gemini API 키 직접 호출 — 타 PC 배포용", "gemini_api")
        self.mode_combo.addItem("통로 C (오프라인): 분석 프롬프트 클립보드 자동 복사", "clipboard")
        idx = self.mode_combo.findData(ai_settings.mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        form.addRow("AI 연동 방식:", self.mode_combo)

        # agy path
        agy_row = QHBoxLayout()
        detected = detect_agy_executable(ai_settings.agy_path) or ""
        self.agy_edit = QLineEdit(ai_settings.agy_path or detected)
        self.agy_edit.setPlaceholderText("비워두면 자동 탐색 (예: agy.exe)")
        btn_agy = QPushButton("찾기")
        btn_agy.clicked.connect(self._browse_agy)
        agy_row.addWidget(self.agy_edit)
        agy_row.addWidget(btn_agy)
        form.addRow("Antigravity CLI 경로:", agy_row)

        # Gemini API Key
        self.api_key_edit = QLineEdit(ai_settings.gemini_api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("AIza... (통로 A 선택 시 필요)")
        form.addRow("Gemini API 키:", self.api_key_edit)

        self.model_edit = QLineEdit(ai_settings.gemini_model or "gemini-2.5-flash")
        form.addRow("Gemini 모델명:", self.model_edit)

        hint = QLabel("※ 원시 BLF 파일 전체는 전송하지 않으며, 요약표·상위 후보 통계·주행 메모만 전송됩니다.")
        hint.setStyleSheet("color: #64748B; font-size: 8.5pt;")
        hint.setWordWrap(True)
        form.addRow("", hint)
        layout.addWidget(ai_group)

        # UI Theme Group
        ui_group = QGroupBox("화면 테마 설정")
        ui_form = QFormLayout(ui_group)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("밝은 엔지니어링 테마 (기본)", False)
        self.theme_combo.addItem("다크 모드", True)
        self.theme_combo.setCurrentIndex(1 if dark_mode else 0)
        ui_form.addRow("기본 테마:", self.theme_combo)
        layout.addWidget(ui_group)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_agy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Antigravity CLI(agy) 실행 파일 선택", "", "Executable (*.exe *.cmd);;All (*.*)")
        if path:
            self.agy_edit.setText(path)

    def get_values(self) -> tuple[AiSettings, bool]:
        settings = AiSettings(
            mode=str(self.mode_combo.currentData()),
            agy_path=self.agy_edit.text().strip(),
            gemini_api_key=self.api_key_edit.text().strip(),
            gemini_model=self.model_edit.text().strip() or "gemini-2.5-flash",
        )
        return settings, bool(self.theme_combo.currentData())
