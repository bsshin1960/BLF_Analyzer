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
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ai.ai_assistant import AiSettings, detect_agy_executable

PROVIDER_MODELS: dict[str, list[str]] = {
    "gemini": [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
    ],
    "claude": [
        "claude-opus-4-20250514",
        "claude-sonnet-4-20250514",
        "claude-3-7-sonnet-20250219",
    ],
    "openai": [
        "gpt-4o",
        "o3-mini",
        "gpt-4.1",
    ],
}

PROVIDER_PLACEHOLDERS: dict[str, str] = {
    "gemini": "AIza... (Gemini API 키 입력)",
    "claude": "sk-ant-... (Claude API 키 입력)",
    "openai": "sk-... (OpenAI API 키 입력)",
}


class SettingsDialog(QDialog):
    """Modal dialog for configuring AI channel (Antigravity CLI / External AI API / Clipboard) and Theme."""

    def __init__(self, ai_settings: AiSettings, dark_mode: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("환경설정")
        self.setMinimumWidth(540)

        layout = QVBoxLayout(self)

        # AI Backend Group
        ai_group = QGroupBox("하이브리드 AI 정밀 분석 설정")
        form = QFormLayout(ai_group)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("통로 B (기본): 내 PC Antigravity CLI (agy) — 추가 비용 없음", "antigravity_cli")
        self.mode_combo.addItem("통로 A (선택): 외부 AI API 키 직접 호출 (Gemini / Claude / OpenAI)", "gemini_api")
        self.mode_combo.addItem("통로 C (오프라인): 분석 프롬프트 클립보드 자동 복사", "clipboard")
        cur_mode = "gemini_api" if ai_settings.mode == "api" else ai_settings.mode
        idx = self.mode_combo.findData(cur_mode)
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

        # Row 1: AI Provider + Model selection (FIRST)
        model_row = QHBoxLayout()
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Gemini (Google)", "gemini")
        self.provider_combo.addItem("Claude (Anthropic)", "claude")
        self.provider_combo.addItem("OpenAI (GPT)", "openai")
        p_idx = self.provider_combo.findData((ai_settings.api_provider or "gemini").lower())
        if p_idx >= 0:
            self.provider_combo.setCurrentIndex(p_idx)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(230)
        model_row.addWidget(self.provider_combo, stretch=1)
        model_row.addWidget(self.model_combo, stretch=2)
        form.addRow("AI 제품 / 모델:", model_row)

        # Row 2: API Key (SECOND)
        self.api_key_edit = QLineEdit(ai_settings.gemini_api_key)
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("API 키:", self.api_key_edit)

        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        self._on_provider_changed(keep_model=ai_settings.gemini_model)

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

    def _on_provider_changed(self, _index: int = 0, keep_model: str = "") -> None:
        provider = str(self.provider_combo.currentData() or "gemini")
        models = PROVIDER_MODELS.get(provider, PROVIDER_MODELS["gemini"])
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if keep_model:
            self.model_combo.setCurrentText(keep_model)
        self.api_key_edit.setPlaceholderText(PROVIDER_PLACEHOLDERS.get(provider, "API 키 입력"))

    def _browse_agy(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Antigravity CLI(agy) 실행 파일 선택",
            "",
            "Executable (*.exe *.cmd);;All (*.*)",
        )
        if path:
            self.agy_edit.setText(path)

    def get_values(self) -> tuple[AiSettings, bool]:
        provider = str(self.provider_combo.currentData() or "gemini")
        default_model = PROVIDER_MODELS.get(provider, ["gemini-2.5-flash"])[0]
        settings = AiSettings(
            mode=str(self.mode_combo.currentData()),
            agy_path=self.agy_edit.text().strip(),
            api_provider=provider,
            gemini_api_key=self.api_key_edit.text().strip(),
            gemini_model=self.model_combo.currentText().strip() or default_model,
        )
        return settings, bool(self.theme_combo.currentData())
