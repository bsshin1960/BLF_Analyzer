"""Explorer-style Google Drive file browser dialog (Open & Save)."""
from __future__ import annotations

import os
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.gdrive_client import DriveEntry, GoogleDriveClient
from ui.widgets.workers import TaskWorker


class GoogleDriveBrowserDialog(QDialog):
    """Explorer-like dialog for browsing/opening/saving files in shared Google Drive folders."""

    def __init__(
        self,
        mode: str = "open",
        extensions: Optional[list[str]] = None,
        default_save_name: str = "",
        local_upload_path: str = "",
        title: str = "공용 구글 드라이브 탐색기",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(740, 500)

        self._mode = mode  # "open" or "save"
        self._extensions = [e.lower() for e in (extensions or [])]
        self._local_upload_path = local_upload_path
        self._client: Optional[GoogleDriveClient] = None
        self._stack: list[tuple[Optional[str], str]] = [(None, "공용 드라이브")]
        self._entries: list[DriveEntry] = []
        self._visible_entries: list[DriveEntry] = []
        self._worker: Optional[TaskWorker] = None
        self.selected_local_path: str = ""
        self.uploaded_name: str = ""

        self._build_ui(default_save_name)
        self._connect_and_load()

    def _build_ui(self, default_save_name: str) -> None:
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # Top navigation bar
        nav = QHBoxLayout()
        self.btn_up = QPushButton("▲ 상위 폴더")
        self.btn_up.clicked.connect(self._go_up)
        self.btn_refresh = QPushButton("↻ 새로고침")
        self.btn_refresh.clicked.connect(self._reload_current)
        self.path_lbl = QLabel("☁️ 공용 드라이브")
        self.path_lbl.setStyleSheet("font-weight: 700; padding: 2px 6px;")
        nav.addWidget(self.btn_up)
        nav.addWidget(self.path_lbl, stretch=1)
        nav.addWidget(self.btn_refresh)
        lay.addLayout(nav)

        # File list table
        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["이름", "종류", "크기", "수정일"])
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl.cellDoubleClicked.connect(self._on_double_click)
        self.tbl.itemSelectionChanged.connect(self._on_selection_changed)
        lay.addWidget(self.tbl, stretch=1)

        # Save filename row (only for save mode)
        if self._mode == "save":
            s_row = QHBoxLayout()
            s_row.addWidget(QLabel("저장 파일명:"))
            self.save_name_edit = QLineEdit(default_save_name)
            s_row.addWidget(self.save_name_edit, stretch=1)
            lay.addLayout(s_row)

        # Filter + progress + action buttons
        bot = QHBoxLayout()
        self.chk_all = QCheckBox("모든 파일 보기")
        self.chk_all.setVisible(bool(self._extensions) and self._mode == "open")
        self.chk_all.toggled.connect(self._render_entries)
        bot.addWidget(self.chk_all)

        self.status_lbl = QLabel("연결 중...")
        bot.addWidget(self.status_lbl, stretch=1)

        self.progress = QProgressBar()
        self.progress.setFixedWidth(150)
        self.progress.setVisible(False)
        bot.addWidget(self.progress)

        self.btn_ok = QPushButton("열기" if self._mode == "open" else "이 폴더에 저장")
        self.btn_ok.setObjectName("PrimaryBtn")
        self.btn_ok.setEnabled(False)
        self.btn_ok.clicked.connect(self._on_accept)
        btn_cancel = QPushButton("취소")
        btn_cancel.clicked.connect(self.reject)
        bot.addWidget(self.btn_ok)
        bot.addWidget(btn_cancel)
        lay.addLayout(bot)

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self.btn_up.setEnabled(not busy and len(self._stack) > 1)
        self.btn_refresh.setEnabled(not busy)
        self.tbl.setEnabled(not busy)
        if busy:
            self.btn_ok.setEnabled(False)
        if msg:
            self.status_lbl.setText(msg)

    def _connect_and_load(self) -> None:
        try:
            self._client = GoogleDriveClient()
        except Exception as exc:
            QMessageBox.warning(self, "구글 드라이브 연결 불가", str(exc))
            self.reject()
            return
        self._reload_current()

    def _reload_current(self) -> None:
        if self._client is None or (self._worker and self._worker.isRunning()):
            return
        folder_id, _ = self._stack[-1]
        self.path_lbl.setText("☁️ " + " / ".join(name for _, name in self._stack))
        self._set_busy(True, "폴더 목록 불러오는 중...")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        fn = self._client.list_shared_roots if folder_id is None else (lambda: self._client.list_folder(folder_id))
        self._worker = TaskWorker(fn)
        self._worker.finished_ok.connect(self._on_list_loaded)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_list_loaded(self, entries: list[DriveEntry]) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self._entries = entries
        # Auto-enter if there is exactly one shared root folder
        if len(self._stack) == 1 and len(entries) == 1 and entries[0].is_folder:
            self._stack.append((entries[0].id, entries[0].name))
            self._reload_current()
            return
        self._render_entries()
        self._set_busy(False, f"{len(self._visible_entries)}개 항목")
        self._on_selection_changed()

    def _render_entries(self) -> None:
        show_all = self.chk_all.isChecked() or not self._extensions or self._mode == "save"
        filtered: list[DriveEntry] = []
        for e in self._entries:
            if e.is_folder:
                filtered.append(e)
            elif show_all:
                filtered.append(e)
            else:
                ext = os.path.splitext(e.name)[1].lower()
                if ext in self._extensions:
                    filtered.append(e)
        self._visible_entries = filtered
        self.tbl.setRowCount(len(filtered))
        for r_i, e in enumerate(filtered):
            icon = "📁 " if e.is_folder else "📄 "
            kind = "폴더" if e.is_folder else (os.path.splitext(e.name)[1].upper().lstrip(".") or "파일")
            vals = [icon + e.name, kind, e.size_text, e.modified_time]
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_i in (1, 2, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl.setItem(r_i, c_i, item)

    def _selected_entry(self) -> Optional[DriveEntry]:
        row = self.tbl.currentRow()
        if 0 <= row < len(self._visible_entries):
            return self._visible_entries[row]
        return None

    def _on_selection_changed(self) -> None:
        if self._mode == "save":
            folder_id, _ = self._stack[-1]
            self.btn_ok.setEnabled(folder_id is not None)
            return
        e = self._selected_entry()
        self.btn_ok.setEnabled(e is not None and not e.is_folder)

    def _on_double_click(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._visible_entries)):
            return
        e = self._visible_entries[row]
        if e.is_folder:
            self._stack.append((e.id, e.name))
            self._reload_current()
        elif self._mode == "open":
            self._on_accept()

    def _go_up(self) -> None:
        if len(self._stack) > 1:
            self._stack.pop()
            self._reload_current()

    def _on_accept(self) -> None:
        if self._client is None or (self._worker and self._worker.isRunning()):
            return
        if self._mode == "open":
            e = self._selected_entry()
            if e is None or e.is_folder:
                return
            self._set_busy(True, f"다운로드 중: {e.name}...")
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setVisible(True)
            self._worker = TaskWorker(self._client.download_file, e, pass_progress=True)
            self._worker.progress.connect(self._on_progress)
            self._worker.finished_ok.connect(self._on_download_done)
            self._worker.failed.connect(self._on_error)
            self._worker.start()
        else:
            folder_id, _ = self._stack[-1]
            if not folder_id:
                QMessageBox.warning(self, "폴더 선택", "저장할 공용 폴더 안으로 들어가 주세요.")
                return
            fname = self.save_name_edit.text().strip()
            if not fname:
                QMessageBox.warning(self, "파일명 입력", "저장할 파일명을 입력해 주세요.")
                return
            self._set_busy(True, f"업로드 중: {fname}...")
            self.progress.setRange(0, 0)
            self.progress.setVisible(True)
            self.uploaded_name = fname
            self._worker = TaskWorker(self._client.upload_file, self._local_upload_path, folder_id, fname)
            self._worker.finished_ok.connect(self._on_upload_done)
            self._worker.failed.connect(self._on_error)
            self._worker.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress.setValue(pct)
        self.status_lbl.setText(msg)

    def _on_download_done(self, local_path: str) -> None:
        self.progress.setVisible(False)
        self.selected_local_path = local_path
        self.accept()

    def _on_upload_done(self, _file_id: str) -> None:
        self.progress.setVisible(False)
        self.accept()

    def _on_error(self, err_text: str) -> None:
        self.progress.setVisible(False)
        self._set_busy(False, "오류 발생")
        QMessageBox.critical(self, "구글 드라이브 오류", err_text)


def open_from_gdrive(
    parent: Optional[QWidget],
    extensions: Optional[list[str]] = None,
    title: str = "공용 구글 드라이브에서 파일 열기",
) -> Optional[str]:
    dlg = GoogleDriveBrowserDialog(mode="open", extensions=extensions, title=title, parent=parent)
    if dlg.exec() and dlg.selected_local_path:
        return dlg.selected_local_path
    return None


def save_to_gdrive(
    parent: Optional[QWidget],
    local_path: str,
    default_name: str,
    title: str = "공용 구글 드라이브에 저장",
) -> Optional[str]:
    dlg = GoogleDriveBrowserDialog(
        mode="save",
        default_save_name=default_name,
        local_upload_path=local_path,
        title=title,
        parent=parent,
    )
    if dlg.exec():
        return dlg.uploaded_name
    return None
