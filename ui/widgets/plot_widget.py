"""High-speed PyQtGraph time-series comparison widget + Matplotlib PNG exporter."""
from __future__ import annotations

from typing import Optional

import matplotlib
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.family"] = "Malgun Gothic"
plt.rcParams["axes.unicode_minus"] = False

pg.setConfigOptions(antialias=True)


class SignalPlotWidget(QWidget):
    """Interactive PyQtGraph waveform comparison plot with 80%/20% train/holdout split."""

    def __init__(self, title: str = "시계열 파형 비교", parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.plot = pg.PlotWidget()
        self.plot.setBackground("#FFFFFF")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setTitle(title, color="#0D2137", size="10.5pt")
        self.plot.setLabel("bottom", "Time (s)", color="#334155")
        self.plot.setLabel("left", "Value", color="#334155")
        self.legend = self.plot.addLegend(offset=(12, 10))
        layout.addWidget(self.plot)

        self._dark = False
        self._last_data: dict = {}

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = dark
        bg = "#0F172A" if dark else "#FFFFFF"
        fg = "#E2E8F0" if dark else "#0D2137"
        lbl_fg = "#CBD5E1" if dark else "#334155"
        self.plot.setBackground(bg)
        self.plot.getAxis("bottom").setPen(fg)
        self.plot.getAxis("left").setPen(fg)
        self.plot.getAxis("bottom").setTextPen(fg)
        self.plot.getAxis("left").setTextPen(fg)
        title = self._last_data.get("title", "시계열 파형 비교")
        y_label = self._last_data.get("y_label", "Value")
        self.plot.setTitle(title, color=fg, size="10.5pt")
        self.plot.setLabel("bottom", "Time (s)", color=lbl_fg)
        self.plot.setLabel("left", y_label, color=lbl_fg)

    def clear_plot(self) -> None:
        self.plot.clear()
        self.legend = self.plot.addLegend(offset=(12, 10))
        self._last_data = {}

    def plot_comparison(
        self,
        cand_t: np.ndarray,
        cand_v: np.ndarray,
        cand_label: str,
        ref_t: Optional[np.ndarray] = None,
        ref_v: Optional[np.ndarray] = None,
        ref_label: str = "기준 신호",
        split_t: Optional[float] = None,
        title: str = "시계열 파형 비교",
        y_label: str = "Value",
    ) -> None:
        """Render reference and candidate curves with optional 80%/20% holdout shading."""
        self.plot.clear()
        self.legend = self.plot.addLegend(offset=(12, 10))
        title_fg = "#E2E8F0" if self._dark else "#0D2137"
        lbl_fg = "#CBD5E1" if self._dark else "#334155"
        self.plot.setTitle(title, color=title_fg, size="10.5pt")
        self.plot.setLabel("bottom", "Time (s)", color=lbl_fg)
        self.plot.setLabel("left", y_label, color=lbl_fg)

        # Downsample if very dense for instant UI responsiveness
        if cand_t.size > 15000:
            step = max(1, cand_t.size // 15000)
            ct, cv = cand_t[::step], cand_v[::step]
        else:
            ct, cv = cand_t, cand_v

        t_end = float(ct[-1]) if ct.size > 0 else 1.0
        if split_t is not None and ct.size > 0 and split_t < t_end:
            region = pg.LinearRegionItem(
                values=[split_t, t_end],
                movable=False,
                brush=pg.mkBrush(0, 168, 232, 28),
                pen=pg.mkPen(None),
            )
            self.plot.addItem(region)
            vline = pg.InfiniteLine(
                pos=split_t,
                angle=90,
                pen=pg.mkPen("#334E68", width=1.4, style=Qt.PenStyle.DashLine),
            )
            self.plot.addItem(vline)

        if ref_t is not None and ref_v is not None and ref_t.size > 0:
            if ref_t.size > 15000:
                step_r = max(1, ref_t.size // 15000)
                rt, rv = ref_t[::step_r], ref_v[::step_r]
            else:
                rt, rv = ref_t, ref_v
            self.plot.plot(rt, rv, pen=pg.mkPen("#0081A7", width=2.0), name=ref_label)

        if ct.size > 0:
            self.plot.plot(ct, cv, pen=pg.mkPen("#E07A5F", width=1.8), name=cand_label)

        self._last_data = {
            "cand_t": ct,
            "cand_v": cv,
            "cand_label": cand_label,
            "ref_t": ref_t,
            "ref_v": ref_v,
            "ref_label": ref_label,
            "split_t": split_t,
            "title": title,
            "y_label": y_label,
        }


def save_validation_png(
    out_path: str,
    cand_t: np.ndarray,
    cand_v: np.ndarray,
    cand_label: str,
    ref_t: Optional[np.ndarray] = None,
    ref_v: Optional[np.ndarray] = None,
    ref_label: str = "기준 신호",
    split_t: Optional[float] = None,
    title: str = "신호 검증 그래프",
    y_label: str = "Value",
) -> None:
    """Export a publication-quality Korean-labeled PNG using Matplotlib."""
    fig, ax = plt.subplots(figsize=(9.5, 4.2), dpi=180)
    if split_t is not None and cand_t.size > 0 and split_t < cand_t[-1]:
        ax.axvspan(split_t, float(cand_t[-1]), color="#E0F2FE", alpha=0.65, label="검증 구간 (20%)")
        ax.axvline(split_t, color="#334E68", linestyle="--", linewidth=1.2)
    if ref_t is not None and ref_v is not None and ref_t.size > 0:
        ax.plot(ref_t, ref_v, color="#0081A7", linewidth=1.8, label=ref_label)
    if cand_t.size > 0:
        ax.plot(cand_t, cand_v, color="#E07A5F", linewidth=1.4, alpha=0.9, label=cand_label)

    ax.set_title(title, fontsize=11, fontweight="bold", color="#0D2137")
    ax.set_xlabel("Time (s)", fontsize=9.5)
    ax.set_ylabel(y_label, fontsize=9.5)
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.legend(loc="best", fontsize=8.5)
    fig.tight_layout()
    fig.savefig(out_path)
    plt.close(fig)
