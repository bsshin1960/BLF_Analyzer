"""Explorer-style Google Drive file browser dialog with Upload, Download, and Drag & Drop."""
from __future__ import annotations

import os
import shutil
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl, Signal
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.gdrive_client import DriveEntry, GoogleDriveClient
from ui.widgets.workers import TaskWorker


class _DriveTableWidget(QTableWidget):
    """QTableWidget supporting Drag-Drop Upload (external -> table) and Drag-Drop Download (table -> desktop/Explorer)."""

    files_dropped = Signal(list)  # list[str] of local file paths

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(0, 4, parent)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self._drag_start_pos: Optional[QPoint] = None
        self._prepare_drag_file: Optional[Callable[[], Optional[str]]] = None

    def set_drag_provider(self, fn: Callable[[], Optional[str]]) -> None:
        self._prepare_drag_file = fn

    # ---- Drag-and-Drop UPLOAD (PC -> Google Drive) ----
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            local_files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
            if local_files:
                event.acceptProposedAction()
                return
        event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if event.mimeData().hasUrls():
            local_files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile() and os.path.isfile(u.toLocalFile())]
            if local_files:
                event.acceptProposedAction()
                self.files_dropped.emit(local_files)
                return
        event.ignore()

    # ---- Drag-and-Drop DOWNLOAD (Google Drive -> PC / Desktop) ----
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._drag_start_pos is None:
            super().mouseMoveEvent(event)
            return
        dist = (event.position().toPoint() - self._drag_start_pos).manhattanLength()
        if dist < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return
        self._drag_start_pos = None
        if self._prepare_drag_file is None:
            return
        local_path = self._prepare_drag_file()
        if not local_path or not os.path.isfile(local_path):
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(local_path)])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.CopyAction)


class GoogleDriveBrowserDialog(QDialog):
    """Explorer-like dialog for browsing, opening, uploading, downloading, and drag-dropping Google Drive files."""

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
        self.resize(880, 560)

        self._mode = mode  # "open" or "save"
        self._extensions = [e.lower() for e in (extensions or [])]
        self._local_upload_path = local_upload_path
        self._client: Optional[GoogleDriveClient] = None
        self._stack: list[tuple[Optional[str], str]] = [(None, "공용 드라이브")]
        self._entries: list[DriveEntry] = []
        self._visible_entries: list[DriveEntry] = []
        self._worker: Optional[TaskWorker] = None
        self._pending_save_as_dest: str = ""
        self.selected_local_path: str = ""
        self.uploaded_name: str = ""

        self._build_ui(default_save_name)
        self._connect_and_load()

    def _build_ui(self, default_save_name: str) -> None:
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # Top navigation + action toolbar
        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.btn_up = QPushButton("▲ 상위 폴더")
        self.btn_up.clicked.connect(self._go_up)
        self.path_lbl = QLabel("☁️ 공용 드라이브")
        self.path_lbl.setStyleSheet("font-weight: 700; padding: 2px 6px;")

        self.btn_new_folder = QPushButton("+ 새 폴더")
        self.btn_new_folder.setToolTip("현재 공용 드라이브 폴더 안에 새 하위 폴더를 만듭니다.")
        self.btn_new_folder.clicked.connect(self._create_new_folder)

        self.btn_upload = QPushButton("⬆ 파일 업로드")
        self.btn_upload.setToolTip("PC의 파일(여러 개 가능)을 현재 공용 드라이브 폴더로 업로드합니다. (창에 끌어다 놓아도 업로드됩니다)")
        self.btn_upload.clicked.connect(self._upload_from_pc)

        self.btn_download = QPushButton("⬇ 내 PC로 저장")
        self.btn_download.setToolTip("선택한 공용 드라이브 파일을 내 PC 원하는 폴더에 저장합니다. (파일을 바탕화면/탐색기로 끌어다 놓아도 저장됩니다)")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._download_to_pc)

        self.btn_refresh = QPushButton("↻ 새로고침")
        self.btn_refresh.clicked.connect(self._reload_current)

        nav.addWidget(self.btn_up)
        nav.addWidget(self.path_lbl, stretch=1)
        nav.addWidget(self.btn_new_folder)
        nav.addWidget(self.btn_upload)
        nav.addWidget(self.btn_download)
        nav.addWidget(self.btn_refresh)
        lay.addLayout(nav)

        # Drag & Drop hint bar
        hint = QLabel("💡 파일 끌어다 놓기 지원: PC 파일을 이 창에 놓으면 자동 업로드 / 목록의 파일을 바탕화면·탐색기로 끌면 자동 다운로드")
        hint.setStyleSheet("color: #64748B; font-size: 8.4pt; padding: 0 4px;")
        lay.addWidget(hint)

        # File list table with Drag & Drop
        self.tbl = _DriveTableWidget(self)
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
        self.tbl.files_dropped.connect(self._start_upload_paths)
        self.tbl.set_drag_provider(self._prepare_drag_download)
        lay.addWidget(self.tbl, stretch=1)

        # Save filename row (only for save mode)
        if self._mode == "save":
            s_row = QHBoxLayout()
            s_row.addWidget(QLabel("저장 파일명:"))
            self.save_name_edit = QLineEdit(default_save_name)
            s_row.addWidget(self.save_name_edit, stretch=1)
            lay.addLayout(s_row)

        # Status + progress + action buttons
        bot = QHBoxLayout()
        self.status_lbl = QLabel("연결 중...")
        bot.addWidget(self.status_lbl, stretch=1)

        self.progress = QProgressBar()
        self.progress.setFixedWidth(170)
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

    def _current_folder_id(self) -> Optional[str]:
        fid = self._stack[-1][0]
        if fid is None and self._client is not None and getattr(self._client, "auth_mode", "") == "oauth":
            return "root"
        return fid

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        in_folder = self._current_folder_id() is not None
        self.btn_up.setEnabled(not busy and len(self._stack) > 1)
        self.btn_refresh.setEnabled(not busy)
        self.btn_new_folder.setEnabled(not busy and in_folder)
        self.btn_upload.setEnabled(not busy and in_folder)
        self.tbl.setEnabled(not busy)
        if busy:
            self.btn_ok.setEnabled(False)
            self.btn_download.setEnabled(False)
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
        folder_id = self._current_folder_id()
        self.path_lbl.setText("☁️ " + " / ".join(name for _, name in self._stack))
        self._set_busy(True, "폴더 목록 불러오는 중...")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)

        fn = self._client.list_shared_roots if folder_id is None else (lambda fid=folder_id: self._client.list_folder(fid))
        self._worker = TaskWorker(fn)
        self._worker.finished_ok.connect(self._on_list_loaded)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_list_loaded(self, entries: list[DriveEntry]) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self._entries = entries
        if len(self._stack) == 1 and len(entries) == 1 and entries[0].is_folder:
            self._stack.append((entries[0].id, entries[0].name))
            self._reload_current()
            return
        self._render_entries()
        self._set_busy(False, f"{len(self._visible_entries)}개 항목")
        self._on_selection_changed()

    def _render_entries(self) -> None:
        self._visible_entries = list(self._entries)
        self.tbl.setRowCount(len(self._visible_entries))
        dir_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        for r_i, e in enumerate(self._visible_entries):
            kind = "폴더" if e.is_folder else (os.path.splitext(e.name)[1].upper().lstrip(".") or "파일")
            vals = [e.name, kind, e.size_text, e.modified_time]
            for c_i, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                if c_i == 0:
                    item.setIcon(dir_icon if e.is_folder else file_icon)
                elif c_i in (1, 2, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl.setItem(r_i, c_i, item)

    def _selected_entry(self) -> Optional[DriveEntry]:
        row = self.tbl.currentRow()
        if 0 <= row < len(self._visible_entries):
            return self._visible_entries[row]
        return None

    def _on_selection_changed(self) -> None:
        e = self._selected_entry()
        is_file = e is not None and not e.is_folder
        self.btn_download.setEnabled(is_file)
        if self._mode == "save":
            self.btn_ok.setEnabled(self._current_folder_id() is not None)
        else:
            self.btn_ok.setEnabled(is_file)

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

    # ---- Create New Folder ----
    def _create_new_folder(self) -> None:
        folder_id = self._current_folder_id()
        if not folder_id or self._client is None or (self._worker and self._worker.isRunning()):
            return
        name, ok = QInputDialog.getText(self, "새 폴더 만들기", "새 폴더 이름:")
        if not ok or not name.strip():
            return
        self._set_busy(True, f"폴더 생성 중: {name.strip()}...")
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self._worker = TaskWorker(self._client.create_folder, name.strip(), folder_id)
        self._worker.finished_ok.connect(lambda _fid: self._reload_current())
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    # ---- Upload (Button & Drag-Drop) ----
    def _upload_from_pc(self) -> None:
        if not self._current_folder_id():
            QMessageBox.warning(self, "폴더 선택", "업로드할 공용 폴더 안으로 들어가 주세요.")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "공용 드라이브에 업로드할 파일 선택", "", "All Files (*.*)")
        if paths:
            self._start_upload_paths(paths)

    def _start_upload_paths(self, local_paths: list[str]) -> None:
        folder_id = self._current_folder_id()
        if not folder_id:
            QMessageBox.warning(self, "폴더 선택", "업로드할 공용 폴더 안으로 들어간 뒤 파일을 놓아 주세요.")
            return
        if self._client is None or (self._worker and self._worker.isRunning()):
            return
        self._set_busy(True, f"업로드 준비 중 ({len(local_paths)}개 파일)...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._worker = TaskWorker(self._client.upload_files, local_paths, folder_id, pass_progress=True)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_multi_upload_done)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_multi_upload_done(self, count: int) -> None:
        self.progress.setVisible(False)
        self.status_lbl.setText(f"✅ {count}개 파일 업로드 완료")
        self._reload_current()

    # ---- Download to PC (Button & Drag-Drop Out) ----
    def _download_to_pc(self) -> None:
        e = self._selected_entry()
        if e is None or e.is_folder or self._client is None or (self._worker and self._worker.isRunning()):
            return
        dest, _ = QFileDialog.getSaveFileName(self, "내 PC에 저장", e.name, "All Files (*.*)")
        if not dest:
            return
        self._pending_save_as_dest = dest
        self._set_busy(True, f"다운로드 중: {e.name}...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._worker = TaskWorker(self._client.download_file, e, pass_progress=True)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_save_as_download_done)
        self._worker.failed.connect(self._on_error)
        self._worker.start()

    def _on_save_as_download_done(self, cached_path: str) -> None:
        self.progress.setVisible(False)
        dest = self._pending_save_as_dest
        self._pending_save_as_dest = ""
        try:
            if dest:
                shutil.copy2(cached_path, dest)
                self._set_busy(False, f"✅ 저장 완료: {os.path.basename(dest)}")
                self._on_selection_changed()
                QMessageBox.information(self, "다운로드 완료", f"파일이 저장되었습니다:\n{dest}")
        except Exception as exc:
            self._on_error(f"파일 복사 실패: {exc}")

    def _prepare_drag_download(self) -> Optional[str]:
        """Prepare a local file path for dragging out of the dialog to Windows Desktop/Explorer."""
        e = self._selected_entry()
        if e is None or e.is_folder or self._client is None or (self._worker and self._worker.isRunning()):
            return None
        cached = self._client.get_cached_path(e)
        if cached:
            return cached
        # For files <= 50 MB, download immediately so drag-out works seamlessly on first drag
        if e.size_bytes <= 50 * 1024 * 1024:
            self.status_lbl.setText(f"드래그 다운로드 준비 중: {e.name}...")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
            try:
                local_path = self._client.download_file(e)
                self.status_lbl.setText(f"드래그 준비 완료: {e.name}")
                return local_path
            except Exception as exc:
                self.status_lbl.setText(f"다운로드 실패: {exc}")
                return None
            finally:
                QApplication.restoreOverrideCursor()

        # For very large files (> 50 MB), download asynchronously first so UI doesn't freeze
        self._set_busy(True, f"대용량 파일 캐시 다운로드 중: {e.name}...")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self._worker = TaskWorker(self._client.download_file, e, pass_progress=True)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_large_drag_cached)
        self._worker.failed.connect(self._on_error)
        self._worker.start()
        return None

    def _on_large_drag_cached(self, local_path: str) -> None:
        self.progress.setVisible(False)
        self._set_busy(False, f"✅ 캐시 완료 — 이제 '{os.path.basename(local_path)}' 파일을 바탕화면/탐색기로 바로 끌어다 놓을 수 있습니다!")
        self._on_selection_changed()

    # ---- Open / Save Accept ----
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
            folder_id = self._current_folder_id()
            if not folder_id:
                QMessageBox.warning(self, "폴더 선택", "저장할 공용 폴더 안으로 들어가 주세요.")
                return
            fname = self.save_name_edit.text().strip()
            if not fname:
                QMessageBox.warning(self, "파일명 입력", "저장할 파일명을 입력해 주세요.")
                return
            self._set_busy(True, f"업로드 중: {fname}...")
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setVisible(True)
            self.uploaded_name = fname
            self._worker = TaskWorker(
                self._client.upload_file,
                self._local_upload_path,
                folder_id,
                fname,
                pass_progress=True,
            )
            self._worker.progress.connect(self._on_progress)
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
        self._on_selection_changed()
        QMessageBox.critical(self, "구글 드라이브 오류", err_text)


def open_from_gdrive(
    parent: Optional[QWidget],
    extensions: Optional[list[str]] = None,
    title: str = "공용 구글 드라이브 탐색기",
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
