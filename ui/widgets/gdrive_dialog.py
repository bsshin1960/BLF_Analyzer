"""Explorer-style Google Drive file browser dialog with Upload, Download, and Drag & Drop."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from typing import Callable, Optional

from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QStandardPaths, QTimer, Qt, QUrl, Signal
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
    QSizePolicy,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.gdrive_client import DriveEntry, GoogleDriveClient
from ui.widgets.workers import TaskWorker

# ---- Active Cloud Session State (remembers the Cloud folder where files were opened) ----
_ACTIVE_CLOUD_FOLDER_ID: Optional[str] = None
_ACTIVE_CLOUD_FOLDER_PATH: str = ""


def set_active_cloud_folder(folder_id: Optional[str], folder_path: str = "") -> None:
    global _ACTIVE_CLOUD_FOLDER_ID, _ACTIVE_CLOUD_FOLDER_PATH
    _ACTIVE_CLOUD_FOLDER_ID = folder_id
    _ACTIVE_CLOUD_FOLDER_PATH = folder_path


def get_active_cloud_folder() -> tuple[Optional[str], str]:
    return _ACTIVE_CLOUD_FOLDER_ID, _ACTIVE_CLOUD_FOLDER_PATH


def clear_active_cloud_folder() -> None:
    global _ACTIVE_CLOUD_FOLDER_ID, _ACTIVE_CLOUD_FOLDER_PATH
    _ACTIVE_CLOUD_FOLDER_ID = None
    _ACTIVE_CLOUD_FOLDER_PATH = ""


def _cloud_explorer_cfg_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cfg_dir = os.path.join(base, "BLF_Analyzer")
    os.makedirs(cfg_dir, exist_ok=True)
    return os.path.join(cfg_dir, "cloud_explorer_path.txt")


def find_cloud_explorer_exe() -> Optional[str]:
    bases: list[str] = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        bases.append(exe_dir)
        bases.append(os.path.dirname(exe_dir))
    bases.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    bases.append(os.getcwd())

    rel_candidates = [
        os.path.join("Cloud_Explorer", "dist", "CloudExplorer", "CloudExplorer.exe"),
        os.path.join("CloudExplorer", "CloudExplorer.exe"),
        os.path.join("dist", "CloudExplorer", "CloudExplorer.exe"),
        "CloudExplorer.exe",
    ]
    for b in bases:
        if not b:
            continue
        for rel in rel_candidates:
            p = os.path.join(b, rel)
            if os.path.isfile(p):
                return p

    cfg = _cloud_explorer_cfg_path()
    if os.path.isfile(cfg):
        try:
            saved = open(cfg, "r", encoding="utf-8").read().strip()
            if saved and os.path.isfile(saved):
                return saved
        except Exception:
            pass
    return None


def launch_cloud_explorer(parent: Optional[QWidget] = None) -> bool:
    """Launch standalone CloudExplorer.exe for managing Google Cloud Drive files."""
    exe_path = find_cloud_explorer_exe()
    if not exe_path:
        picked, _ = QFileDialog.getOpenFileName(
            parent,
            "CloudExplorer.exe 위치 선택",
            "",
            "CloudExplorer (CloudExplorer.exe);;Executable (*.exe)",
        )
        if not picked or not os.path.isfile(picked):
            return False
        exe_path = picked
        try:
            with open(_cloud_explorer_cfg_path(), "w", encoding="utf-8") as f:
                f.write(exe_path)
        except Exception:
            pass
    try:
        subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))
        return True
    except Exception as exc:
        QMessageBox.critical(parent, "클라우드 탐색기 실행 실패", f"CloudExplorer.exe를 실행할 수 없습니다:\n{exc}")
        return False


def upload_result_to_cloud(
    parent: Optional[QWidget],
    local_path: str,
    filename: Optional[str] = None,
    folder_id: Optional[str] = None,
    folder_path: str = "",
) -> Optional[str]:
    """Upload a single result file directly into the source Cloud folder."""
    fid = folder_id or _ACTIVE_CLOUD_FOLDER_ID
    fpath = folder_path or _ACTIVE_CLOUD_FOLDER_PATH or "클라우드"
    if not fid:
        return None
    target_name = filename or os.path.basename(local_path)
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    QApplication.processEvents()
    try:
        client = GoogleDriveClient()
        client.upload_file(local_path, fid, filename=target_name)
        return f"{fpath} / {target_name}"
    except Exception as exc:
        QMessageBox.critical(parent, "클라우드 저장 실패", f"클라우드 업로드 중 오류가 발생했습니다:\n{exc}")
        return None
    finally:
        QApplication.restoreOverrideCursor()


def upload_results_to_cloud(
    parent: Optional[QWidget],
    local_paths: list[str],
    folder_id: Optional[str] = None,
    folder_path: str = "",
) -> Optional[tuple[int, str]]:
    """Upload multiple result files directly into the source Cloud folder."""
    fid = folder_id or _ACTIVE_CLOUD_FOLDER_ID
    fpath = folder_path or _ACTIVE_CLOUD_FOLDER_PATH or "클라우드"
    if not fid or not local_paths:
        return None
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    QApplication.processEvents()
    try:
        client = GoogleDriveClient()
        cnt = client.upload_files(local_paths, fid)
        return cnt, fpath
    except Exception as exc:
        QMessageBox.critical(parent, "클라우드 일괄 저장 실패", f"클라우드 업로드 중 오류가 발생했습니다:\n{exc}")
        return None
    finally:
        QApplication.restoreOverrideCursor()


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
        title: str = "클라우드 탐색기",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 560)

        self._mode = mode  # "open" or "save"
        self._extensions = [e.lower() for e in (extensions or [])]
        self._local_upload_path = local_upload_path
        self._client: Optional[GoogleDriveClient] = None
        self._stack: list[tuple[Optional[str], str]] = [(None, "클라우드")]
        self._entries: list[DriveEntry] = []
        self._visible_entries: list[DriveEntry] = []
        self._worker: Optional[TaskWorker] = None
        self._pending_save_as_dest: str = ""
        self.selected_local_path: str = ""
        self.selected_folder_id: Optional[str] = None
        self.selected_folder_path: str = ""
        self.selected_filename: str = ""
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
        self._base_title = self.windowTitle()

        self.btn_new_folder = QPushButton("+ 새 폴더")
        self.btn_new_folder.setToolTip("현재 공용 드라이브 폴더 안에 새 하위 폴더를 만듭니다.")
        self.btn_new_folder.clicked.connect(self._create_new_folder)

        self.btn_upload = QPushButton("⬆ 업로드")
        self.btn_upload.setToolTip("PC의 파일(여러 개 가능)을 현재 공용 드라이브 폴더로 업로드합니다. (창에 끌어다 놓아도 업로드됩니다)")
        self.btn_upload.clicked.connect(self._upload_from_pc)

        self.btn_download = QPushButton("⬇ 다운로드")
        self.btn_download.setToolTip("선택한 공용 드라이브 파일을 내 PC 다운로드 폴더에 저장합니다. (파일을 바탕화면/탐색기로 끌어다 놓아도 저장됩니다)")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._download_to_pc)

        self.btn_cloud_explorer = QPushButton("☁️ 탐색기")
        self.btn_cloud_explorer.setToolTip("독립 클라우드 탐색기(CloudExplorer.exe)를 실행합니다.")
        self.btn_cloud_explorer.clicked.connect(self._launch_cloud_explorer)

        self.btn_refresh = QPushButton("↻ 새로고침")
        self.btn_refresh.clicked.connect(self._reload_current)

        for _b in (self.btn_up, self.btn_new_folder, self.btn_upload, self.btn_download, self.btn_cloud_explorer, self.btn_refresh):
            _b.setStyleSheet("padding: 5px 8px;")
            _b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            _b.adjustSize()

        nav.addWidget(self.btn_up)
        nav.addStretch(1)
        nav.addWidget(self.btn_new_folder)
        nav.addWidget(self.btn_upload)
        nav.addWidget(self.btn_download)
        nav.addWidget(self.btn_cloud_explorer)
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
        sub_path = " / ".join(name for _, name in self._stack[1:])
        self.setWindowTitle(f"{self._base_title} — {sub_path}" if sub_path else self._base_title)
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

    # ---- Launch External CloudExplorer.exe ----
    def _launch_cloud_explorer(self) -> None:
        if launch_cloud_explorer(self):
            self.status_lbl.setText("☁️ 탐색기(CloudExplorer.exe) 실행됨")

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
        downloads_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        if not downloads_dir or not os.path.isdir(downloads_dir):
            downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        default_dest = os.path.join(downloads_dir, e.name)
        dest, _ = QFileDialog.getSaveFileName(self, "다운로드 저장", default_dest, "All Files (*.*)")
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
            self.selected_folder_id = self._current_folder_id()
            self.selected_folder_path = " / ".join(name for _, name in self._stack)
            self.selected_filename = e.name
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


def open_from_gdrive_with_info(
    parent: Optional[QWidget],
    extensions: Optional[list[str]] = None,
    title: str = "클라우드 탐색기",
    track_folder: bool = True,
) -> Optional[tuple[str, Optional[str], str, str]]:
    """Launch CloudExplorer.exe in selection mode and return (local_path, folder_id, folder_path, original_filename)."""
    exe_path = find_cloud_explorer_exe()
    if not exe_path:
        picked, _ = QFileDialog.getOpenFileName(
            parent,
            "CloudExplorer.exe 위치 선택",
            "",
            "CloudExplorer (CloudExplorer.exe);;Executable (*.exe)",
        )
        if not picked or not os.path.isfile(picked):
            return None
        exe_path = picked
        try:
            with open(_cloud_explorer_cfg_path(), "w", encoding="utf-8") as f:
                f.write(exe_path)
        except Exception:
            pass

    sel_json = os.path.join(tempfile.gettempdir(), f"BLF_Analyzer_cloud_sel_{uuid.uuid4().hex[:8]}.json")
    try:
        if os.path.isfile(sel_json):
            os.remove(sel_json)
    except Exception:
        pass

    try:
        proc = subprocess.Popen([exe_path, "--select-output", sel_json], cwd=os.path.dirname(exe_path))
    except Exception as exc:
        QMessageBox.critical(parent, "Cloud Explorer 실행 실패", f"CloudExplorer.exe를 실행할 수 없습니다:\n{exc}")
        return None

    result_holder: list[Optional[tuple[str, Optional[str], str, str]]] = [None]
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(200)
    exts_lower = [e.lower() for e in (extensions or [])]

    def _poll() -> None:
        if os.path.isfile(sel_json):
            try:
                with open(sel_json, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                return
            try:
                os.remove(sel_json)
            except Exception:
                pass

            local_path = str(data.get("local_path") or "").strip()
            is_folder = bool(data.get("is_folder", False))
            folder_id = str(data.get("drive_folder_id") or "").strip() or None
            display_path = str(data.get("drive_display_path") or "").strip()
            entry_name = str(data.get("drive_entry_name") or "").strip()

            if is_folder and os.path.isdir(local_path):
                matched = []
                for fn in sorted(os.listdir(local_path)):
                    fp = os.path.join(local_path, fn)
                    if os.path.isfile(fp) and (not exts_lower or os.path.splitext(fn)[1].lower() in exts_lower):
                        matched.append(fp)
                if len(matched) == 1:
                    local_path = matched[0]
                    entry_name = os.path.basename(local_path)
                    is_folder = False
                else:
                    QMessageBox.information(
                        parent,
                        "파일 선택 안내",
                        "폴더 대신 불러올 파일을 선택한 뒤 [✓ 선택] 버튼을 눌러 주세요.",
                    )
                    return

            if local_path and os.path.isfile(local_path):
                if not entry_name:
                    entry_name = os.path.basename(local_path)
                folder_display = display_path
                suffix = f" / {entry_name}"
                if folder_display.endswith(suffix):
                    folder_display = folder_display[: -len(suffix)]
                if not folder_display:
                    folder_display = "내 드라이브"

                if track_folder and folder_id:
                    set_active_cloud_folder(folder_id, folder_display)

                result_holder[0] = (local_path, folder_id, folder_display, entry_name)
                try:
                    proc.terminate()
                except Exception:
                    pass
                timer.stop()
                loop.quit()
                return

        if proc.poll() is not None:
            timer.stop()
            loop.quit()

    timer.timeout.connect(_poll)
    timer.start()
    loop.exec()

    try:
        if os.path.isfile(sel_json):
            os.remove(sel_json)
    except Exception:
        pass

    if result_holder[0] is not None and parent is not None:
        win = parent.window()
        if win is not None:
            win.raise_()
            win.activateWindow()

    return result_holder[0]


def open_from_gdrive(
    parent: Optional[QWidget],
    extensions: Optional[list[str]] = None,
    title: str = "클라우드 탐색기",
    track_folder: bool = True,
) -> Optional[str]:
    res = open_from_gdrive_with_info(parent, extensions=extensions, title=title, track_folder=track_folder)
    return res[0] if res else None


def save_to_gdrive(
    parent: Optional[QWidget],
    local_path: str,
    default_name: str,
    title: str = "클라우드에 저장",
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
