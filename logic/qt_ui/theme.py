# language: Python 3.11+, file: logic/qt_ui/theme.py, target: Native Qt6 palettes, QSS stylesheets, and low-RAM SVG flag icon cache
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import tempfile
import time
from typing import Any

from PySide6.QtCore import QByteArray, QEvent, QObject, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QMouseEvent, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QDialog, QToolTip, QWidget

THEMES: dict[str, dict[str, str]] = {
    "oled": {
        "label": "OLED Pitch Black (Default)",
        "bg": "#040608",
        "panel": "#0b0e14",
        "panel2": "#070a0f",
        "row_alt": "#090c11",
        "row_hover": "#131b26",
        "line": "#1f2937",
        "line_soft": "#141b24",
        "text": "#eef3fa",
        "text_strong": "#ffffff",
        "muted": "#96a4b8",
        "accent": "#60a5fa",
        "input_bg": "#030507",
        "btn_bg": "#111722",
        "btn_hover": "#1a2433",
        "th_bg": "#0d121a",
        "th_text": "#ced9e8",
        "active_row": "#152740",
        "good": "#3fb950",
        "warn": "#d29922",
        "bad": "#f85149",
        "money": "#79b68a",
    },
    "midnight": {
        "label": "Midnight Slate",
        "bg": "#0b0e13",
        "panel": "#151a22",
        "panel2": "#10141b",
        "row_alt": "#121720",
        "row_hover": "#1c2431",
        "line": "#27313f",
        "line_soft": "#1b222c",
        "text": "#e8edf4",
        "text_strong": "#ffffff",
        "muted": "#9aa6b8",
        "accent": "#58a6ff",
        "input_bg": "#0b0e13",
        "btn_bg": "#1c232e",
        "btn_hover": "#222b38",
        "th_bg": "#171d26",
        "th_text": "#c4cfde",
        "active_row": "#1d2c42",
        "good": "#3fb950",
        "warn": "#d29922",
        "bad": "#f85149",
        "money": "#79b68a",
    },
    "nordic": {
        "label": "Nordic Cool",
        "bg": "#1c212b",
        "panel": "#242b38",
        "panel2": "#202632",
        "row_alt": "#212734",
        "row_hover": "#2c3546",
        "line": "#384357",
        "line_soft": "#2d3647",
        "text": "#e9eef7",
        "text_strong": "#ffffff",
        "muted": "#a6b4c9",
        "accent": "#88c0d0",
        "input_bg": "#181d26",
        "btn_bg": "#2b3444",
        "btn_hover": "#344054",
        "th_bg": "#262e3d",
        "th_text": "#d8e2f0",
        "active_row": "#2a3f57",
        "good": "#3fb950",
        "warn": "#d29922",
        "bad": "#f85149",
        "money": "#79b68a",
    },
    "emerald": {
        "label": "Emerald Pitch",
        "bg": "#0a120f",
        "panel": "#111d18",
        "panel2": "#0d1713",
        "row_alt": "#0f1a15",
        "row_hover": "#182a22",
        "line": "#243c32",
        "line_soft": "#192c24",
        "text": "#e7f3ec",
        "text_strong": "#ffffff",
        "muted": "#93b0a2",
        "accent": "#34d399",
        "input_bg": "#08100d",
        "btn_bg": "#162820",
        "btn_hover": "#1f382d",
        "th_bg": "#13231c",
        "th_text": "#c3ddd0",
        "active_row": "#173629",
        "good": "#3fb950",
        "warn": "#d29922",
        "bad": "#f85149",
        "money": "#79b68a",
    },
    "daylight": {
        "label": "Daylight (Light Mode)",
        "bg": "#f4f6fa",
        "panel": "#ffffff",
        "panel2": "#eef2f7",
        "row_alt": "#f8fafc",
        "row_hover": "#e5eef9",
        "line": "#cbd5e1",
        "line_soft": "#e2e8f0",
        "text": "#182230",
        "text_strong": "#0b1220",
        "muted": "#526176",
        "accent": "#1d64d8",
        "input_bg": "#ffffff",
        "btn_bg": "#eef2f7",
        "btn_hover": "#e2e8f0",
        "th_bg": "#e9eff7",
        "th_text": "#1e293b",
        "active_row": "#dbeafe",
        "good": "#15803d",
        "warn": "#a16207",
        "bad": "#dc2626",
        "money": "#15803d",
    },
}

DENSITY_METRICS: dict[str, dict[str, int]] = {
    "compact": {"font_pt": 10, "row_h": 28, "ctrl_h": 28},
    "comfortable": {"font_pt": 11, "row_h": 34, "ctrl_h": 31},
    "large": {"font_pt": 12, "row_h": 40, "ctrl_h": 35},
}


def resolve_palette(ui_cfg: dict[str, Any] | None) -> dict[str, Any]:
    cfg = ui_cfg if isinstance(ui_cfg, dict) else {}
    tkey = str(cfg.get("theme") or "oled").strip().lower()
    if tkey not in THEMES:
        tkey = "oled"
    pal = dict(THEMES[tkey])
    pal["key"] = tkey
    accent = str(cfg.get("accent") or "").strip()
    if len(accent) == 7 and accent.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in accent[1:]):
        pal["accent"] = accent
    dens = str(cfg.get("density") or "comfortable").strip().lower()
    if dens not in DENSITY_METRICS:
        dens = "comfortable"
    pal["density"] = dens
    pal["high_contrast"] = bool(cfg.get("high_contrast", False))
    pal.update(DENSITY_METRICS[dens])
    return pal


def build_qpalette(pal: dict[str, Any]) -> QPalette:
    """Build a QPalette synced with the active app theme so self.palette() never disagrees with QSS."""
    qp = QPalette()
    bg = QColor(pal["bg"])
    panel = QColor(pal["panel"])
    input_bg = QColor(pal["input_bg"])
    row_alt = QColor(pal["row_alt"])
    text = QColor(pal["text"])
    text_strong = QColor(pal["text_strong"])
    muted = QColor(pal["muted"])
    accent = QColor(pal["accent"])
    btn_bg = QColor(pal["btn_bg"])
    qp.setColor(QPalette.ColorRole.Window, bg)
    qp.setColor(QPalette.ColorRole.WindowText, text)
    qp.setColor(QPalette.ColorRole.Base, input_bg)
    qp.setColor(QPalette.ColorRole.AlternateBase, row_alt)
    qp.setColor(QPalette.ColorRole.ToolTipBase, panel)
    qp.setColor(QPalette.ColorRole.ToolTipText, text_strong)
    qp.setColor(QPalette.ColorRole.Text, text)
    qp.setColor(QPalette.ColorRole.Button, btn_bg)
    qp.setColor(QPalette.ColorRole.ButtonText, text_strong)
    qp.setColor(QPalette.ColorRole.BrightText, text_strong)
    qp.setColor(QPalette.ColorRole.Highlight, accent)
    qp.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    qp.setColor(QPalette.ColorRole.Link, accent)
    qp.setColor(QPalette.ColorRole.PlaceholderText, muted)
    return qp


@lru_cache(maxsize=64)
def _cached_arrow_svg_url(direction: str, color_hex: str) -> str:
    """Write a tiny crisp vector SVG triangle icon in temp dir and return a QSS-safe url(...) path."""
    col = str(color_hex or "#eef3fa").strip()
    safe_col = "".join(ch for ch in col if ch.isalnum()) or "eef3fa"
    d = "up" if direction == "up" else "down"
    pts = "5,2.2 1.2,7.6 8.8,7.6" if d == "up" else "1.2,2.6 8.8,2.6 5,8.0"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" viewBox="0 0 10 10">'
        f'<polygon points="{pts}" fill="{col}"/></svg>'
    )
    try:
        icon_dir = Path(tempfile.gettempdir()) / "fm27_scout_ui_icons"
        icon_dir.mkdir(parents=True, exist_ok=True)
        path = icon_dir / f"arrow_{d}_{safe_col}.svg"
        if not path.is_file() or path.read_text(encoding="utf-8") != svg:
            path.write_text(svg, encoding="utf-8")
        return path.as_posix()
    except OSError:
        return ""


def build_qss(pal: dict[str, Any], zoom_pct: int = 100) -> str:
    scale = max(0.75, min(1.8, zoom_pct / 100.0))
    font_px = max(12, round(pal["font_pt"] * 1.24 * scale))
    ctrl_h = max(26, round(pal["ctrl_h"] * scale))
    is_light = pal["key"] == "daylight"
    btn_active_bg = pal["accent"] if is_light else "#1c3b64"
    btn_primary_bg = pal["accent"] if is_light else "#1f4e8c"
    btn_primary_hover = pal["accent"] if is_light else "#275ea6"
    danger_border = "#dc2626" if is_light else "#5b2323"
    danger_fg = "#b91c1c" if is_light else "#ff938e"
    list_hover_bg = "#e2e8f0" if is_light else "#1b2330"
    list_sel_hover_bg = "#bfdbfe" if is_light else "#1c3454"
    input_hover_bg = "#f1f5f9" if is_light else "#121923"
    input_hover_border = "#94a3b8" if is_light else "#475569"
    row_hover_bg = "rgba(15, 23, 42, 0.06)" if is_light else "rgba(148, 163, 184, 0.12)"
    row_hover_border = "rgba(15, 23, 42, 0.16)" if is_light else "rgba(148, 163, 184, 0.26)"
    arrow_down_muted = _cached_arrow_svg_url("down", pal["muted"])
    arrow_down_strong = _cached_arrow_svg_url("down", pal["text_strong"])
    arrow_up_text = _cached_arrow_svg_url("up", pal["text"])
    arrow_down_text = _cached_arrow_svg_url("down", pal["text"])
    qss_combo_down = f'image: url("{arrow_down_muted}"); width: 9px; height: 9px;' if arrow_down_muted else "width: 0px; height: 0px;"
    qss_combo_down_hi = f'image: url("{arrow_down_strong}"); width: 9px; height: 9px;' if arrow_down_strong else ""
    qss_sb_up = f'image: url("{arrow_up_text}"); width: 9px; height: 9px;' if arrow_up_text else "width: 0px; height: 0px;"
    qss_sb_down = f'image: url("{arrow_down_text}"); width: 9px; height: 9px;' if arrow_down_text else "width: 0px; height: 0px;"

    return f"""
QWidget {{
    background-color: {pal['bg']};
    color: {pal['text']};
    font-family: "Segoe UI", "Inter", -apple-system, sans-serif;
    font-size: {font_px}px;
}}
QMainWindow, QDialog {{
    background-color: {pal['bg']};
}}
QFrame#HeaderBar {{
    background-color: {pal['panel']};
    border-bottom: 1px solid {pal['line']};
}}
QFrame#ToolBar, QFrame#FilterBar {{
    background-color: {pal['panel2']};
    border-bottom: 1px solid {pal['line']};
}}
QFrame#Card {{
    background-color: {pal['panel2']};
    border: 1px solid {pal['line']};
    border-radius: 8px;
}}
QFrame#InfoBox {{
    background-color: rgba(96, 165, 250, 0.08);
    border: 1px solid rgba(96, 165, 250, 0.30);
    border-radius: 7px;
}}
QFrame#DrawerPanel {{
    background-color: {pal['panel']};
    border-left: 1px solid {pal['line']};
}}
QLabel {{
    background: transparent;
}}
QLabel#BrandTitle {{
    font-size: {font_px + 2}px;
    font-weight: 700;
    color: {pal['text_strong']};
}}
QLabel#CardTitle {{
    font-size: {font_px + 1}px;
    font-weight: 700;
    color: {pal['text_strong']};
}}
QLabel#MutedLabel {{
    color: {pal['muted']};
    font-size: {max(9, font_px - 1)}px;
}}
QLabel#Pill {{
    background-color: {pal['panel2']};
    border: 1px solid {pal['line']};
    border-radius: 10px;
    padding: 2px 9px;
    color: {pal['muted']};
    font-size: {max(9, font_px - 1)}px;
}}
QLabel#PillOk {{
    background-color: {pal['panel2']};
    border: 1px solid #264c2e;
    border-radius: 10px;
    padding: 2px 9px;
    color: {pal['good']};
    font-size: {max(9, font_px - 1)}px;
}}
QLabel#PillWarn {{
    background-color: rgba(210, 153, 34, 0.14);
    border: 1px solid rgba(210, 153, 34, 0.55);
    border-radius: 10px;
    padding: 2px 9px;
    color: {pal['warn']};
    font-weight: 600;
    font-size: {max(9, font_px - 1)}px;
}}
QLabel#StatusPill {{
    background-color: {pal['panel']};
    border: 1px solid {pal['line']};
    border-radius: 5px;
    padding: 2px 8px;
    color: {pal['text']};
    font-size: {max(9, font_px - 1)}px;
}}
QLabel#HintChip {{
    background-color: rgba(96, 165, 250, 0.08);
    border: 1px solid rgba(96, 165, 250, 0.25);
    border-radius: 5px;
    padding: 3px 8px;
    color: {pal['muted']};
    font-size: {max(10, font_px - 2)}px;
}}
QPushButton {{
    background-color: {pal['btn_bg']};
    color: {pal['text']};
    border: 1px solid {pal['line']};
    border-radius: 5px;
    padding: 3px 10px;
    min-height: {ctrl_h - 6}px;
    font-weight: 500;
}}
QPushButton:hover {{
    background-color: {pal['btn_hover']};
    border-color: {pal['accent']};
}}
QPushButton:disabled {{
    opacity: 0.45;
    color: {pal['muted']};
}}
QPushButton[variant="primary"] {{
    background-color: {btn_primary_bg};
    border-color: {pal['accent']};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{
    background-color: {btn_primary_hover};
}}
QPushButton[variant="active"], QPushButton:checked {{
    background-color: {btn_active_bg};
    border-color: {pal['accent']};
    color: #ffffff;
    font-weight: 600;
}}
QPushButton[variant="danger"] {{
    border-color: {danger_border};
    color: {danger_fg};
}}
QPushButton[variant="danger"]:hover {{
    background-color: rgba(248, 81, 73, 0.16);
    border-color: {pal['bad']};
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: {pal['input_bg']};
    color: {pal['text']};
    border: 1px solid {pal['line']};
    border-radius: 5px;
    padding: 2px 8px;
    min-height: {ctrl_h - 6}px;
    selection-background-color: {pal['accent']};
}}
QLineEdit:hover:!disabled, QComboBox:hover:!disabled, QSpinBox:hover:!disabled, QDoubleSpinBox:hover:!disabled {{
    background-color: {input_hover_bg};
    border-color: {input_hover_border};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {pal['accent']};
}}
QListWidget {{
    background-color: {pal['panel']};
    color: {pal['text']};
    border: 1px solid {pal['line']};
    border-radius: 6px;
    padding: 2px;
    outline: 0;
}}
QListWidget::item {{
    padding: 4px 8px;
    border-radius: 4px;
}}
QListWidget::item:hover {{
    background-color: {list_hover_bg};
    color: {pal['text_strong']};
}}
QListWidget::item:selected {{
    background-color: {pal['active_row']};
    color: {pal['text_strong']};
}}
QListWidget::item:selected:hover {{
    background-color: {list_sel_hover_bg};
    color: {pal['text_strong']};
}}
QListWidget::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid {pal['line']};
    background-color: {pal['input_bg']};
}}
QListWidget::indicator:checked {{
    background-color: {pal['accent']};
    border-color: {pal['accent']};
}}
QFrame#SettingRow {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
}}
QFrame#SettingRow:hover {{
    background-color: {row_hover_bg};
    border-color: {row_hover_border};
}}
QFrame#CurveCell {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
}}
QFrame#CurveCell:hover {{
    background-color: {row_hover_bg};
    border-color: {row_hover_border};
}}
QFrame#CurveCell QDoubleSpinBox {{
    padding: 4px 2px;
}}
QComboBox {{
    combobox-popup: 0;
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox::down-arrow {{
    {qss_combo_down}
}}
QComboBox::down-arrow:hover, QComboBox::down-arrow:on {{
    {qss_combo_down_hi}
}}
QComboBox QAbstractItemView {{
    background-color: {pal['panel']};
    color: {pal['text']};
    border: 1px solid {pal['line']};
    outline: 0;
    padding: 2px;
    selection-background-color: {pal['active_row']};
    selection-color: {pal['text_strong']};
}}
QComboBox QAbstractItemView::item {{
    padding: 4px 8px;
    min-height: 22px;
}}
QComboBox QAbstractItemView QScrollBar:vertical {{
    background: {pal['panel2']};
    width: 16px;
    margin: 18px 0 18px 0;
    border-left: 1px solid {pal['line_soft']};
}}
QComboBox QAbstractItemView QScrollBar::handle:vertical {{
    background: {pal['line']};
    min-height: 26px;
    border-radius: 4px;
    margin: 2px;
}}
QComboBox QAbstractItemView QScrollBar::handle:vertical:hover {{
    background: {pal['accent']};
}}
QComboBox QAbstractItemView QScrollBar::sub-line:vertical {{
    height: 18px;
    subcontrol-position: top;
    subcontrol-origin: margin;
    background: {pal['btn_bg']};
    border-bottom: 1px solid {pal['line_soft']};
}}
QComboBox QAbstractItemView QScrollBar::sub-line:vertical:hover {{
    background: {pal['btn_hover']};
}}
QComboBox QAbstractItemView QScrollBar::add-line:vertical {{
    height: 18px;
    subcontrol-position: bottom;
    subcontrol-origin: margin;
    background: {pal['btn_bg']};
    border-top: 1px solid {pal['line_soft']};
}}
QComboBox QAbstractItemView QScrollBar::add-line:vertical:hover {{
    background: {pal['btn_hover']};
}}
QComboBox QAbstractItemView QScrollBar::up-arrow:vertical {{
    {qss_sb_up}
}}
QComboBox QAbstractItemView QScrollBar::down-arrow:vertical {{
    {qss_sb_down}
}}
QComboBox QAbstractItemView QScrollBar[comboArrow="true"]::up-arrow:vertical,
QComboBox QAbstractItemView QScrollBar[comboArrow="true"]::down-arrow:vertical {{
    image: none;
    width: 0px;
    height: 0px;
    border: none;
}}
QCheckBox {{
    spacing: 6px;
    background: transparent;
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid {pal['line']};
    background-color: {pal['input_bg']};
}}
QCheckBox::indicator:checked {{
    background-color: {pal['accent']};
    border-color: {pal['accent']};
}}
QProgressBar {{
    background-color: {pal['input_bg']};
    border: 1px solid {pal['line']};
    border-radius: 5px;
    text-align: center;
    color: {pal['text_strong']};
    font-size: {max(9, font_px - 2)}px;
    font-weight: 600;
}}
QProgressBar::chunk {{
    background-color: {pal['accent']};
    border-radius: 4px;
}}
QTabWidget::pane {{
    border: 1px solid {pal['line']};
    border-radius: 6px;
    background-color: {pal['panel']};
}}
QTabBar::tab {{
    background-color: {pal['bg']};
    color: {pal['muted']};
    border: 1px solid {pal['line']};
    border-radius: 6px;
    padding: 5px 11px;
    margin-right: 4px;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    background-color: {btn_active_bg};
    border-color: {pal['accent']};
    color: #ffffff;
    font-weight: 600;
}}
QTabBar::tab:hover:!selected {{
    color: {pal['text_strong']};
}}
QTableView {{
    background-color: {pal['bg']};
    alternate-background-color: {pal['row_alt']};
    gridline-color: {pal['line_soft']};
    border: none;
    selection-background-color: {pal['active_row']};
    selection-color: {pal['text_strong']};
}}
QHeaderView::section {{
    background-color: {pal['th_bg']};
    color: {pal['th_text']};
    border: none;
    border-right: 1px solid {pal['line_soft']};
    border-bottom: 1px solid {pal['line']};
    padding: 5px 8px;
    font-weight: 700;
    font-size: {max(11, font_px - 1)}px;
}}
QFrame#InlineFilterStrip {{
    background-color: {pal['panel2']};
    border-bottom: 1px solid {pal['line']};
}}
QSplitter::handle {{
    background-color: {pal['line']};
}}
QSplitter::handle:hover {{
    background-color: {pal['accent']};
}}
QHeaderView::section:hover {{
    background-color: {pal['btn_hover']};
    color: {pal['text_strong']};
}}
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: {pal['bg']};
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {pal['line']};
    min-height: 28px;
    border-radius: 5px;
}}
QScrollBar::handle:vertical:hover {{
    background: {pal['muted']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: {pal['bg']};
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {pal['line']};
    min-width: 28px;
    border-radius: 5px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {pal['muted']};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QSlider::groove:horizontal {{
    height: 5px;
    background: {pal['bg']};
    border-radius: 3px;
    border: 1px solid {pal['line_soft']};
}}
QSlider::sub-page:horizontal {{
    background: {pal['accent']};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 7px;
    background: {pal['text_strong']};
    border: 2px solid {pal['accent']};
}}
QSlider::handle:horizontal:hover {{
    background: {pal['accent']};
    border: 2px solid {pal['text_strong']};
}}
QMenu {{
    background-color: {pal['panel']};
    color: {pal['text']};
    border: 1px solid {pal['line']};
    padding: 4px;
}}
QMenu::item {{
    padding: 5px 14px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {pal['active_row']};
    color: {pal['text_strong']};
}}
QToolTip {{
    background-color: {pal['panel']};
    color: {pal['text_strong']};
    border: 1px solid {pal['accent']};
    padding: 5px 8px;
    border-radius: 6px;
    font-size: {max(14, font_px + 1)}px;
}}
"""


def stat_color(val: Any, pal: dict[str, Any], invert: bool = False) -> QColor:
    is_light = pal["key"] == "daylight"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return QColor(pal["muted"])
    if invert:
        if v <= 5:
            return QColor("#15803d" if is_light else "#2ed44d")
        if v <= 10:
            return QColor("#a16207" if is_light else "#eac127")
        if v <= 14:
            return QColor("#1f2937" if is_light else "#e2e8f0")
        return QColor(pal["bad"])
    if v >= 15:
        return QColor("#15803d" if is_light else "#2ed44d")
    if v >= 10:
        return QColor("#a16207" if is_light else "#eac127")
    if v >= 6:
        return QColor("#1f2937" if is_light else "#e2e8f0")
    return QColor("#64748b" if is_light else "#7f8896")


def parse_masked_stat_range(val: Any) -> tuple[int, int] | None:
    """Parse a masked or exported 1-20 attribute string like '12-15', '15–19', or '16' into (lo, hi)."""
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not s or s in ("—", "-", "--", "–", "N/A"):
        return None
    norm = s.replace("–", "-").replace("—", "-")
    if "-" in norm:
        parts = [p.strip() for p in norm.split("-", 1)]
        if len(parts) == 2 and parts[0].isascii() and parts[0].isdigit() and parts[1].isascii() and parts[1].isdigit():
            lo, hi = int(parts[0]), int(parts[1])
            if 1 <= lo <= 20 and 1 <= hi <= 20:
                return (min(lo, hi), max(lo, hi))
        return None
    if norm.isascii() and norm.isdigit():
        v = int(norm)
        if 1 <= v <= 20:
            return (v, v)
    return None


def masked_stat_color(val: Any, pal: dict[str, Any], invert: bool = False) -> tuple[QColor, bool, bool]:
    """Return (QColor, is_stat20, has_numeric_band) for a masked attribute string using FM-style band coloring."""
    parsed = parse_masked_stat_range(val)
    if parsed is None:
        return QColor(pal.get("muted", "#96a4b8")), False, False
    lo, hi = parsed
    if lo == hi and lo == 20 and not invert:
        is_light = pal.get("key") == "daylight"
        return QColor("#15803d" if is_light else "#2ed44d"), True, True
    mid = (lo + hi) / 2.0
    return stat_color(mid, pal, invert=invert), False, True


def ability_color(val: Any, pal: dict[str, Any]) -> QColor:
    """3-tier ability color for CA / PA / Proj CA:
    - >= 155: slightly darker rich readable green
    - 130..154: distinct light mint-green (replaces blue)
    - < 130: readable neutral grey (replaces full white)
    """
    is_light = pal.get("key") == "daylight"
    try:
        v = float(val)
    except (TypeError, ValueError):
        return QColor(pal.get("muted", "#96a4b8"))
    if v >= 155:
        return QColor("#166534" if is_light else "#1f9d55")
    if v >= 130:
        return QColor("#22a559" if is_light else "#86efac")
    return QColor("#64748b" if is_light else "#94a3b8")


def score_color(val: Any, pal: dict[str, Any]) -> QColor:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return QColor(pal["muted"])
    if v >= 78:
        return QColor(pal["good"])
    if v < 62:
        return QColor(pal["muted"])
    return QColor(pal["text"])


@lru_cache(maxsize=256)
def flag_pixmap(code: str, width: int = 26, height: int = 19) -> QPixmap:
    """Render an SVG flag at 2x HiDPI resolution with crisp subtle border (~2 KB each)."""
    import ui as core_ui

    raw = core_ui._get_flag_svg_bytes(code.upper())
    if not raw:
        return QPixmap()
    dpr = 2
    pm = QPixmap(width * dpr, height * dpr)
    pm.setDevicePixelRatio(float(dpr))
    pm.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(raw))
    if renderer.isValid():
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        renderer.render(painter, QRectF(0.5, 0.5, width - 1.0, height - 1.0))
        # Subtle crisp border so white/dark flags stand out clearly on OLED Pitch Black
        painter.setPen(QColor(255, 255, 255, 55))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(QRectF(0.5, 0.5, width - 1.0, height - 1.0))
        painter.end()
    return pm



def flag_strip_pixmap(keys: list[str] | tuple[str, ...], width: int = 26, height: int = 19) -> QPixmap:
    clean = [k for k in keys if k and k.upper() != "XX"][:3]
    if not clean:
        return QPixmap()
    if len(clean) == 1:
        return flag_pixmap(clean[0], width, height)
    gap = 4
    dpr = 2
    total_w = len(clean) * width + (len(clean) - 1) * gap
    pm = QPixmap(total_w * dpr, height * dpr)
    pm.setDevicePixelRatio(float(dpr))
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    for i, k in enumerate(clean):
        painter.drawPixmap(i * (width + gap), 0, flag_pixmap(k, width, height))
    painter.end()
    return pm


# ─────────────────────────────────────────────────────────────────────
# FM27 Auto-Contrast Club Color Engine (WCAG-safe on OLED & Daylight)
# ─────────────────────────────────────────────────────────────────────
CLUB_COLOR_NONE = 0xFF000000


def _srgb_rel_lum(r: int, g: int, b: int) -> float:
    def _lin(ch: int) -> float:
        c = ch / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast_ratio(l1: float, l2: float) -> float:
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _rgb_to_hsl(r: int, g: int, b: int) -> tuple[float, float, float]:
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    l = 0.5 * (mx + mn)
    d = mx - mn
    if d < 1e-6:
        return 0.0, 0.0, l
    s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == rf:
        h = ((gf - bf) / d + (6.0 if gf < bf else 0.0)) / 6.0
    elif mx == gf:
        h = ((bf - rf) / d + 2.0) / 6.0
    else:
        h = ((rf - gf) / d + 4.0) / 6.0
    return h % 1.0, s, l


def _hsl_to_rgb(h: float, s: float, l: float) -> tuple[int, int, int]:
    if s <= 1e-6:
        v = max(0, min(255, int(round(l * 255.0))))
        return v, v, v
    q = l * (1.0 + s) if l < 0.5 else (l + s - l * s)
    p = 2.0 * l - q

    def _hue(t: float) -> float:
        t = t % 1.0
        if t < 1.0 / 6.0:
            return p + (q - p) * 6.0 * t
        if t < 0.5:
            return q
        if t < 2.0 / 3.0:
            return p + (q - p) * (2.0 / 3.0 - t) * 6.0
        return p

    return (
        max(0, min(255, int(round(_hue(h + 1.0 / 3.0) * 255.0)))),
        max(0, min(255, int(round(_hue(h) * 255.0)))),
        max(0, min(255, int(round(_hue(h - 1.0 / 3.0) * 255.0)))),
    )


def _deterministic_club_rgb(club_uid: int, club_name: str) -> tuple[int, int]:
    """Stable non-black, non-white fallback color pair consistent across Players, Clubs & Stats."""
    h_val = 0
    if club_name:
        acc = 2166136261
        for ch in club_name.strip().lower().encode("utf-8", errors="ignore"):
            acc = ((acc ^ ch) * 16777619) & 0xFFFFFFFF
        h_val = acc
    elif club_uid >= 0:
        h_val = (int(club_uid) * 2654435761) & 0xFFFFFFFF
    hue = ((h_val % 360) / 360.0)
    sat = 0.52 + ((h_val >> 9) % 24) / 100.0
    lit = 0.40 + ((h_val >> 15) % 14) / 100.0
    r, g, b = _hsl_to_rgb(hue, sat, lit)
    return ((r << 16) | (g << 8) | b), 0xFAFAFA


def resolve_club_rgb_pair(
    bg_rgb: int | None,
    fg_rgb: int | None,
    *,
    club_uid: int = -1,
    club_name: str = "",
) -> tuple[int, int]:
    """Return concrete 24-bit (bg_rgb, fg_rgb), falling back deterministically if absent."""
    if bg_rgb is not None and 0 <= int(bg_rgb) < CLUB_COLOR_NONE:
        bg_c = int(bg_rgb) & 0xFFFFFF
        fg_c = (int(fg_rgb) & 0xFFFFFF) if (fg_rgb is not None and 0 <= int(fg_rgb) < CLUB_COLOR_NONE) else 0xFAFAFA
        return bg_c, fg_c
    return _deterministic_club_rgb(club_uid, club_name)


@lru_cache(maxsize=4096)
def _club_bg_rgb_cached(
    bg_rgb: int,
    fg_rgb: int,
    base_rgb: int,
    is_light: bool,
    emphasis: bool,
) -> tuple[int, int, int]:
    """Auto-adjust pure-black/pure-white/extreme club colors and blend for WCAG readability."""
    r1, g1, b1 = (bg_rgb >> 16) & 0xFF, (bg_rgb >> 8) & 0xFF, bg_rgb & 0xFF
    r2, g2, b2 = (fg_rgb >> 16) & 0xFF, (fg_rgb >> 8) & 0xFF, fg_rgb & 0xFF
    h1, s1, l1 = _rgb_to_hsl(r1, g1, b1)
    h2, s2, l2 = _rgb_to_hsl(r2, g2, b2)

    bg_is_extreme = s1 < 0.16 or l1 < 0.08 or l1 > 0.90
    fg_is_chromatic = s2 >= 0.20 and 0.07 < l2 < 0.90

    if bg_is_extreme:
        if fg_is_chromatic:
            # E.g. Real Madrid (#FAFAFA/#17285C), Tottenham (#FFFFFF/#17285C), AC Milan (#1E2021/#CF1C2C):
            # gently grey out the pure white/black while carrying the club's true secondary hue!
            h = h2
            s = max(0.28, min(0.68, s2 * 0.85))
            l = 0.44 if l1 > 0.5 else 0.36
        else:
            # Pure black & white clubs (Juventus, Beşiktaş, Newcastle):
            # grey out slightly into crisp cool slate/silver so it never vanishes or blinds text!
            h, s, l = 0.60, 0.12, (0.48 if not is_light else 0.56)
    else:
        h = h1
        s = max(0.24, min(0.88, s1))
        # Lift very dark hues (Chelsea #001489, Aston Villa #480024, PSG #17285C) so hue is clearly visible,
        # and tame neon/bright yellows (Dortmund #FFD900) so text contrast stays crisp!
        if is_light:
            l = max(0.36, min(0.62, l1))
        else:
            l = max(0.34, min(0.54, l1))

    ar, ag, ab = _hsl_to_rgb(h, s, l)
    br, bg_b, bb = (base_rgb >> 16) & 0xFF, (base_rgb >> 8) & 0xFF, base_rgb & 0xFF

    if is_light:
        alpha = 0.22 if emphasis else 0.12
    else:
        alpha = 0.34 if emphasis else 0.19

    rr = int(round(br * (1.0 - alpha) + ar * alpha))
    rg = int(round(bg_b * (1.0 - alpha) + ag * alpha))
    rb = int(round(bb * (1.0 - alpha) + ab * alpha))

    # Exact sRGB luminance clamp guaranteeing crisp readability for ALL text & colored numeric columns!
    lum = _srgb_rel_lum(rr, rg, rb)
    if not is_light:
        max_lum = 0.072 if emphasis else 0.028
        min_lum = 0.022 if emphasis else 0.013
        if lum > max_lum:
            lo_f, hi_f = 0.0, 1.0
            for _ in range(10):
                mid = 0.5 * (lo_f + hi_f)
                if _srgb_rel_lum(int(round(rr * mid)), int(round(rg * mid)), int(round(rb * mid))) > max_lum:
                    hi_f = mid
                else:
                    lo_f = mid
            rr = int(round(rr * lo_f))
            rg = int(round(rg * lo_f))
            rb = int(round(rb * lo_f))
        elif lum < min_lum:
            lo_a, hi_a = 0, 96
            for _ in range(8):
                mid = (lo_a + hi_a) // 2
                if _srgb_rel_lum(min(255, rr + mid), min(255, rg + mid), min(255, rb + mid)) < min_lum:
                    lo_a = mid + 1
                else:
                    hi_a = mid
            rr = min(255, rr + lo_a)
            rg = min(255, rg + lo_a)
            rb = min(255, rb + lo_a)
    else:
        min_lum = 0.72 if emphasis else 0.80
        max_lum = 0.915 if emphasis else 0.945
        if lum < min_lum:
            lo_t, hi_t = 0.0, 1.0
            for _ in range(10):
                mid = 0.5 * (lo_t + hi_t)
                tr = int(round(rr + (255 - rr) * mid))
                tg = int(round(rg + (255 - rg) * mid))
                tb = int(round(rb + (255 - rb) * mid))
                if _srgb_rel_lum(tr, tg, tb) < min_lum:
                    lo_t = mid
                else:
                    hi_t = mid
            rr = int(round(rr + (255 - rr) * hi_t))
            rg = int(round(rg + (255 - rg) * hi_t))
            rb = int(round(rb + (255 - rb) * hi_t))
        elif lum > max_lum:
            drop = 18 if emphasis else 11
            rr = max(0, rr - drop)
            rg = max(0, rg - drop)
            rb = max(0, rb - drop)

    return max(0, min(255, rr)), max(0, min(255, rg)), max(0, min(255, rb))


def club_row_bg_color(
    bg_rgb: int | None,
    fg_rgb: int | None,
    pal: dict[str, Any],
    *,
    club_uid: int = -1,
    club_name: str = "",
    emphasis: bool = False,
) -> QColor:
    """Return an auto-contrast-adjusted QColor for a club row or compact club cell."""
    c_bg, c_fg = resolve_club_rgb_pair(bg_rgb, fg_rgb, club_uid=club_uid, club_name=club_name)
    is_light = str(pal.get("key") or "").lower() == "daylight"
    base_q = QColor(pal.get("bg", "#ffffff" if is_light else "#040608"))
    base_rgb = (base_q.red() << 16) | (base_q.green() << 8) | base_q.blue()
    r, g, b = _club_bg_rgb_cached(c_bg, c_fg, base_rgb, is_light, emphasis)
    return QColor(r, g, b)


def club_cell_fg_color(bg_col: QColor, pal: dict[str, Any], *, is_managed: bool = False) -> QColor:
    """Return a high-contrast foreground text QColor guaranteed readable over `bg_col`."""
    is_light = str(pal.get("key") or "").lower() == "daylight"
    if is_managed:
        cand = QColor("#854d0e" if is_light else "#fde047")
    else:
        cand = QColor(pal.get("text_strong", "#0f172a" if is_light else "#ffffff"))
    bg_l = _srgb_rel_lum(bg_col.red(), bg_col.green(), bg_col.blue())
    fg_l = _srgb_rel_lum(cand.red(), cand.green(), cand.blue())
    if _contrast_ratio(bg_l, fg_l) >= 5.0:
        return cand
    # Auto-flip to whichever of crisp white or crisp ink-black gives higher contrast
    w_cr = _contrast_ratio(bg_l, 1.0)
    b_cr = _contrast_ratio(bg_l, _srgb_rel_lum(15, 23, 42))
    return QColor("#ffffff") if w_cr >= b_cr else QColor("#0f172a")


@lru_cache(maxsize=2048)
def _club_badge_pixmap_cached(bg_rgb: int, fg_rgb: int, width: int, height: int, is_light: bool) -> QPixmap:
    dpr = 2
    pm = QPixmap(width * dpr, height * dpr)
    pm.setDevicePixelRatio(float(dpr))
    pm.fill(Qt.GlobalColor.transparent)

    # Gently grey pure black on OLED or pure white on Daylight inside the mini crest swatch too!
    r1, g1, b1 = (bg_rgb >> 16) & 0xFF, (bg_rgb >> 8) & 0xFF, bg_rgb & 0xFF
    r2, g2, b2 = (fg_rgb >> 16) & 0xFF, (fg_rgb >> 8) & 0xFF, fg_rgb & 0xFF
    if not is_light:
        if r1 < 18 and g1 < 18 and b1 < 18:
            r1, g1, b1 = 36, 40, 48
        if r2 < 18 and g2 < 18 and b2 < 18:
            r2, g2, b2 = 36, 40, 48
    else:
        if r1 > 242 and g1 > 242 and b1 > 242:
            r1, g1, b1 = 232, 236, 242
        if r2 > 242 and g2 > 242 and b2 > 242:
            r2, g2, b2 = 232, 236, 242

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(0.75, 0.75, width - 1.5, height - 1.5)

    clip = QPainterPath()
    clip.addRoundedRect(rect, 3.0, 3.0)
    p.setClipPath(clip)

    # Left half: primary club color (BG); right half: secondary club color (FG)
    split_x = width * 0.56
    p.fillRect(QRectF(0, 0, split_x, height), QColor(r1, g1, b1))
    p.fillRect(QRectF(split_x, 0, width - split_x, height), QColor(r2, g2, b2))

    p.setClipping(False)
    border_c = QColor(15, 23, 42, 95) if is_light else QColor(255, 255, 255, 115)
    p.setPen(border_c)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect, 3.0, 3.0)
    p.end()
    return pm


def club_badge_pixmap(
    bg_rgb: int | None,
    fg_rgb: int | None,
    pal: dict[str, Any],
    *,
    club_uid: int = -1,
    club_name: str = "",
    width: int = 16,
    height: int = 14,
) -> QPixmap:
    """Return a cached 2x HiDPI dual-color club crest swatch pixmap."""
    c_bg, c_fg = resolve_club_rgb_pair(bg_rgb, fg_rgb, club_uid=club_uid, club_name=club_name)
    is_light = str(pal.get("key") or "").lower() == "daylight"
    return _club_badge_pixmap_cached(c_bg, c_fg, width, height, is_light)


def clear_pixmap_caches() -> None:
    """Release all cached QPixmap objects safely before QApplication teardown."""
    flag_pixmap.cache_clear()
    _club_badge_pixmap_cached.cache_clear()
    _club_emblem_pixmap.cache_clear()
    _stats_bars_pixmap.cache_clear()


_COMBO_ARROW_SB_CLS: Any = None


def _get_combo_arrow_sb_class() -> Any:
    """Lazily define _ComboArrowScrollBar ONCE at module level (prevents Shiboken QMetaObject leaks!)."""
    global _COMBO_ARROW_SB_CLS
    if _COMBO_ARROW_SB_CLS is not None:
        return _COMBO_ARROW_SB_CLS
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPolygonF
    from PySide6.QtWidgets import QScrollBar, QStyle, QStyleOptionSlider

    class _ComboArrowScrollBar(QScrollBar):
        def paintEvent(self, event: Any) -> None:
            super().paintEvent(event)
            if self.orientation() != Qt.Orientation.Vertical:
                return
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            sub_r = self.style().subControlRect(
                QStyle.ComplexControl.CC_ScrollBar, opt, QStyle.SubControl.SC_ScrollBarSubLine, self
            )
            add_r = self.style().subControlRect(
                QStyle.ComplexControl.CC_ScrollBar, opt, QStyle.SubControl.SC_ScrollBarAddLine, self
            )
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            arrow_col = self.palette().color(QPalette.ColorRole.ButtonText)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(arrow_col)
            if sub_r.isValid() and sub_r.height() >= 8:
                cx = sub_r.center().x() + 0.5
                cy = sub_r.center().y() + 0.5
                p.drawPolygon(QPolygonF([
                    QPointF(cx, cy - 3.2),
                    QPointF(cx - 4.0, cy + 2.4),
                    QPointF(cx + 4.0, cy + 2.4),
                ]))
            if add_r.isValid() and add_r.height() >= 8:
                cx = add_r.center().x() + 0.5
                cy = add_r.center().y() + 0.5
                p.drawPolygon(QPolygonF([
                    QPointF(cx, cy + 3.2),
                    QPointF(cx - 4.0, cy - 2.4),
                    QPointF(cx + 4.0, cy - 2.4),
                ]))
            p.end()

    _COMBO_ARROW_SB_CLS = _ComboArrowScrollBar
    return _COMBO_ARROW_SB_CLS


def install_scrollable_combo(cb: Any, *, max_visible: int = 16) -> None:
    """Equip a QComboBox popup with crisp vector top/bottom scroll-arrow buttons (zero class leak)."""
    cb.setMaxVisibleItems(max(8, int(max_visible)))
    view = cb.view()
    if view is not None:
        sb_cls = _get_combo_arrow_sb_class()
        sb = sb_cls(Qt.Orientation.Vertical, view)
        sb.setProperty("comboArrow", True)
        view.setVerticalScrollBar(sb)
        view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)


def hide_tooltip_now() -> None:
    """Dismiss any active Qt tooltip immediately (0 ms), bypassing Qt6's ~300 ms hideTip grace timer."""
    if not QToolTip.isVisible():
        return
    QToolTip.hideText()
    app = QApplication.instance()
    if app is None:
        return
    for tl in QApplication.topLevelWidgets():
        try:
            if tl.isVisible() and tl.metaObject().className() == "QTipLabel":
                tl.hide()
        except RuntimeError:
            pass


def hide_tooltip_if_left(widget: QWidget) -> None:
    """Dismiss active tooltip in 0 ms unless cursor is still over a QTipLabel clamped atop widget."""
    if not QToolTip.isVisible():
        return
    try:
        gpos = QCursor.pos()
        if widget.isVisible() and widget.rect().contains(widget.mapFromGlobal(gpos)):
            w_under = QApplication.widgetAt(gpos)
            if w_under is not None and w_under.metaObject().className() == "QTipLabel":
                return
    except RuntimeError:
        pass
    hide_tooltip_now()


_REACTIVE_TIP_DISMISS_EVENTS = frozenset((
    QEvent.Type.Leave,
    QEvent.Type.Wheel,
    QEvent.Type.MouseButtonPress,
    QEvent.Type.WindowDeactivate,
    QEvent.Type.ApplicationDeactivate,
))


class ReactiveTooltipFilter(QObject):
    """App-wide O(1) event filter making every hover tooltip dismiss instantaneously on mouse leave/scroll/click."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if et not in _REACTIVE_TIP_DISMISS_EVENTS:
            return False
        if not QToolTip.isVisible():
            return False
        if et != QEvent.Type.Leave:
            hide_tooltip_now()
            return False
        if not isinstance(obj, QWidget):
            return False
        try:
            cls_name = obj.metaObject().className()
        except RuntimeError:
            return False
        if cls_name == "QTipLabel":
            hide_tooltip_now()
            return False
        gpos = QCursor.pos()
        w_under = QApplication.widgetAt(gpos)
        # Keep tooltip alive ONLY if it spawned/clamped directly under cursor while still inside obj
        try:
            if obj.isVisible() and obj.rect().contains(obj.mapFromGlobal(gpos)):
                if w_under is not None and (w_under is obj or w_under.metaObject().className() == "QTipLabel"):
                    return False
        except RuntimeError:
            return False
        if w_under is not None and w_under is not obj:
            try:
                if w_under.metaObject().className() != "QTipLabel":
                    # Preserve tooltip when moving between a parent frame that owns a tooltip and its tooltip-less child
                    if obj.isAncestorOf(w_under) and not w_under.toolTip():
                        return False
                    if w_under.isAncestorOf(obj) and bool(w_under.toolTip()):
                        return False
            except RuntimeError:
                pass
        hide_tooltip_now()
        return False


class PopupDismissSwallowFilter(QObject):
    """App-wide event filter ensuring clicks outside any open dropdown/popup only dismiss it, never activating what lies underneath."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._swallowed_buttons: set[Qt.MouseButton] = set()
        self._swallow_context_until: float = 0.0

    @staticmethod
    def _is_point_in_any_visible_popup(gpos: Any) -> bool:
        for tl in QApplication.topLevelWidgets():
            try:
                if not tl.isVisible():
                    continue
                if tl.windowType() != Qt.WindowType.Popup:
                    continue
                if tl.metaObject().className() == "QTipLabel":
                    continue
                if tl.frameGeometry().contains(gpos):
                    return True
            except RuntimeError:
                pass
        return False

    @staticmethod
    def _close_open_popups() -> None:
        seen: set[int] = set()
        for _ in range(8):
            p = QApplication.activePopupWidget()
            if p is None:
                break
            pid = id(p)
            if pid in seen:
                break
            seen.add(pid)
            try:
                p.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
                pw = p.parentWidget()
                if pw is not None and hasattr(pw, "hidePopup") and callable(pw.hidePopup):
                    pw.hidePopup()
                else:
                    p.hide()
            except RuntimeError:
                break

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if et == QEvent.Type.Show:
            if isinstance(obj, QWidget):
                try:
                    if obj.windowType() == Qt.WindowType.Popup and obj.metaObject().className() != "QTipLabel":
                        obj.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
                except RuntimeError:
                    pass
            return False

        if et in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            popup = QApplication.activePopupWidget()
            if popup is None:
                self._swallowed_buttons.clear()
                return False
            try:
                if not popup.isVisible() or popup.metaObject().className() == "QTipLabel":
                    self._swallowed_buttons.clear()
                    return False
            except RuntimeError:
                self._swallowed_buttons.clear()
                return False
            if isinstance(event, QMouseEvent):
                gpos = event.globalPosition().toPoint()
            else:
                gpos = QCursor.pos()
            if self._is_point_in_any_visible_popup(gpos):
                return False
            btn = event.button() if isinstance(event, QMouseEvent) else Qt.MouseButton.LeftButton
            self._swallowed_buttons.add(btn)
            if btn == Qt.MouseButton.RightButton:
                self._swallow_context_until = time.monotonic() + 0.25
            hide_tooltip_now()
            try:
                popup.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
            except RuntimeError:
                pass
            if isinstance(popup, QDialog):
                # Dialog-backed popups (e.g. PositionPitchPopup) run reject() in mousePressEvent with WA_NoMouseReplay=True
                return False
            self._close_open_popups()
            return True

        if et == QEvent.Type.MouseButtonRelease:
            if self._swallowed_buttons and isinstance(event, QMouseEvent):
                btn = event.button()
                if btn in self._swallowed_buttons:
                    self._swallowed_buttons.discard(btn)
                    if btn == Qt.MouseButton.RightButton:
                        self._swallow_context_until = time.monotonic() + 0.15
                    return True
            return False

        if et == QEvent.Type.ContextMenu:
            if time.monotonic() < self._swallow_context_until:
                self._swallow_context_until = 0.0
                return True
            return False

        if et == QEvent.Type.ApplicationDeactivate:
            self._swallowed_buttons.clear()
            self._swallow_context_until = 0.0
            return False

        return False


def install_reactive_tooltip_filter(app: QApplication | None) -> ReactiveTooltipFilter | None:
    """Install ReactiveTooltipFilter and PopupDismissSwallowFilter once on QApplication (idempotent, zero idle cost)."""
    if app is None:
        return None
    if not isinstance(getattr(app, "_fm27_popup_dismiss_filter", None), PopupDismissSwallowFilter):
        pflt = PopupDismissSwallowFilter(app)
        app.installEventFilter(pflt)
        setattr(app, "_fm27_popup_dismiss_filter", pflt)
    existing = getattr(app, "_fm27_reactive_tip_filter", None)
    if isinstance(existing, ReactiveTooltipFilter):
        return existing
    flt = ReactiveTooltipFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_fm27_reactive_tip_filter", flt)
    return flt


def loan_cell_tint_color(pal: dict[str, Any] | None) -> QColor:
    """Return a very slight, matte, non-shiny background wash applied ONLY to the player's Name cell."""
    is_light = bool(pal) and str(pal.get("key") or "").lower() == "daylight"
    if is_light:
        return QColor(59, 114, 168, 22)
    return QColor(102, 146, 188, 24)


def loan_badge_colors(pal: dict[str, Any] | None, *, selected: bool = False) -> tuple[QColor, QColor, QColor]:
    """Return (fg, bg, border) QColors for a subtle, flat, non-shiny Loan indicator adapted to light, dark, and selected rows."""
    is_light = bool(pal) and str(pal.get("key") or "").lower() == "daylight"
    if selected:
        if is_light:
            return QColor("#153352"), QColor(255, 255, 255, 165), QColor(0, 0, 0, 0)
        return QColor("#cfe4f7"), QColor(15, 28, 44, 150), QColor(0, 0, 0, 0)
    if is_light:
        return QColor("#36587a"), QColor(59, 114, 168, 24), QColor(0, 0, 0, 0)
    return QColor("#93b3d1"), QColor(102, 146, 188, 24), QColor(0, 0, 0, 0)


def compute_loan_badge_layout(
    rect: QRect,
    text: str,
    name_font: QFont,
    *,
    is_on_loan: bool,
) -> tuple[QRectF, str, QFont, int, str] | None:
    """Compute exact (pill_rect, badge_txt, badge_font, max_name_w, elided_name) for a loaned player's Name cell.

    Shared by both painting (`paint_name_with_loan_badge`) and instant hover hit-testing so they never drift.
    """
    if not is_on_loan or rect.width() < 30 or rect.height() <= 0:
        return None

    f_badge = QFont(name_font)
    f_badge.setWeight(QFont.Weight.DemiBold)
    px = f_badge.pixelSize()
    if px > 0:
        f_badge.setPixelSize(max(8, int(round(px * 0.72))))
    else:
        pt = f_badge.pointSize()
        f_badge.setPointSize(max(7, int(round((pt if pt > 0 else 10) * 0.72))))
    fm_b = QFontMetrics(f_badge)

    badge_txt = "Loan"
    gap = 6
    bw = fm_b.horizontalAdvance(badge_txt) + 8
    if rect.width() < bw + gap + 28:
        badge_txt = "L"
        gap = 4
        bw = fm_b.horizontalAdvance(badge_txt) + 6
        if rect.width() < bw + gap + 12:
            return None

    max_name_w = max(1, rect.width() - bw - gap)
    fm_n = QFontMetrics(name_font)
    elided = fm_n.elidedText(text, Qt.TextElideMode.ElideRight, max_name_w)
    drawn_w = min(max_name_w, fm_n.horizontalAdvance(elided)) if elided else 0
    bh = min(rect.height(), max(10, min(max(12, rect.height() - 3), fm_b.height() + 2)))
    max_bx = rect.x() + rect.width() - bw
    bx = rect.x() if drawn_w <= 0 else min(max_bx, rect.x() + drawn_w + gap)
    by = rect.y() + (rect.height() - bh) * 0.5
    pill = QRectF(float(bx), float(by), float(bw), float(bh))
    return pill, badge_txt, f_badge, max_name_w, elided


def loan_badge_hit_rect(pill: QRectF, cell_rect: QRect) -> QRect:
    """Return a crisp, cell-clamped hover hit rect around the Loan badge pill."""
    return pill.toAlignedRect().adjusted(-1, -3, 2, 3).intersected(cell_rect)


def paint_name_with_loan_badge(
    painter: QPainter,
    rect: QRect,
    text: str,
    name_font: QFont,
    name_color: QColor,
    pal: dict[str, Any] | None,
    *,
    is_on_loan: bool,
    selected: bool = False,
    align: int = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
) -> None:
    """Paint a player name (elided right) with a subtle, flat, non-shiny Loan indicator right beside it."""
    if rect.width() <= 0 or rect.height() <= 0:
        return
    painter.save()
    try:
        painter.setClipRect(rect)
        layout = compute_loan_badge_layout(rect, text, name_font, is_on_loan=is_on_loan)
        if layout is None:
            painter.setFont(name_font)
            fm = QFontMetrics(name_font)
            painter.setPen(name_color)
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
            painter.drawText(rect, int(align), elided)
            return

        pill, badge_txt, f_badge, max_name_w, elided = layout
        painter.setFont(name_font)
        painter.setPen(name_color)
        name_rect = QRect(rect.x(), rect.y(), max_name_w, rect.height())
        # Force left-alignment when placing the badge immediately to the right of the name so badge never overlaps centered text
        name_align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        painter.drawText(name_rect, name_align, elided)

        fg_c, bg_c, bd_c = loan_badge_colors(pal, selected=selected)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(bg_c)
        if bd_c.alpha() == 0:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(pill, 3.0, 3.0)
        else:
            painter.setPen(QPen(bd_c, 1.0))
            painter.drawRoundedRect(pill.adjusted(0.5, 0.5, -0.5, -0.5), 3.0, 3.0)
        painter.setFont(f_badge)
        painter.setPen(fg_c)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, badge_txt)
    finally:
        painter.restore()


@lru_cache(maxsize=16)
def _club_emblem_pixmap(accent_hex: str, fg_hex: str, size: int = 16) -> QPixmap:
    """Crisp 2x HiDPI Club Shield/Crest vector badge distinguishing Club Columns from Player Columns."""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(float(dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = float(size)
    shield = QPainterPath()
    shield.moveTo(s * 0.50, s * 0.08)
    shield.lineTo(s * 0.88, s * 0.22)
    shield.lineTo(s * 0.84, s * 0.58)
    shield.quadTo(s * 0.78, s * 0.80, s * 0.50, s * 0.93)
    shield.quadTo(s * 0.22, s * 0.80, s * 0.16, s * 0.58)
    shield.lineTo(s * 0.12, s * 0.22)
    shield.closeSubpath()

    accent = QColor(accent_hex)
    fg = QColor(fg_hex)
    fill_c = QColor(accent)
    fill_c.setAlpha(48)
    p.setBrush(fill_c)
    p.setPen(QPen(accent, 1.35))
    p.drawPath(shield)

    # Diagonal crest stripe + subtle horizontal bar inside shield
    p.save()
    p.setClipPath(shield)
    stripe = QColor(accent)
    stripe.setAlpha(115)
    p.fillRect(QRectF(s * 0.50, s * 0.08, s * 0.42, s * 0.88), stripe)
    p.setPen(QPen(fg, 1.15))
    p.drawLine(int(round(s * 0.30)), int(round(s * 0.44)), int(round(s * 0.70)), int(round(s * 0.44)))
    p.drawLine(int(round(s * 0.34)), int(round(s * 0.62)), int(round(s * 0.66)), int(round(s * 0.62)))
    p.restore()
    p.end()
    return pm


def club_columns_icon(pal: dict[str, Any] | None, size: int = 16, *, on_active: bool = False) -> QIcon:
    """Return a crisp Club Shield/Crest QIcon for the Clubs tab Edit Club Columns button & dialog."""
    p = pal or {}
    is_light = str(p.get("key") or "").lower() == "daylight"
    if on_active and is_light:
        accent = "#ffffff"
        fg = "#dbeafe"
    else:
        accent = str(p.get("accent") or "#60a5fa")
        fg = str(p.get("text_strong") or "#ffffff")
    return QIcon(_club_emblem_pixmap(accent, fg, size))


@lru_cache(maxsize=16)
def _stats_bars_pixmap(accent_hex: str, fg_hex: str, size: int = 16) -> QPixmap:
    """Crisp 2x HiDPI Statistics Bar-Chart vector badge for Edit Stats Columns."""
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(float(dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = float(size)
    accent = QColor(accent_hex)
    fg = QColor(fg_hex)
    muted = QColor(fg)
    muted.setAlpha(155)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(muted)
    p.drawRoundedRect(QRectF(s * 0.12, s * 0.50, s * 0.20, s * 0.38), 1.5, 1.5)
    p.setBrush(accent)
    p.drawRoundedRect(QRectF(s * 0.40, s * 0.22, s * 0.20, s * 0.66), 1.5, 1.5)
    p.setBrush(fg)
    p.drawRoundedRect(QRectF(s * 0.68, s * 0.36, s * 0.20, s * 0.52), 1.5, 1.5)
    p.setPen(QPen(muted, 1.1))
    p.drawLine(int(round(s * 0.08)), int(round(s * 0.90)), int(round(s * 0.92)), int(round(s * 0.90)))
    p.end()
    return pm


def stats_columns_icon(pal: dict[str, Any] | None, size: int = 16, *, on_active: bool = False) -> QIcon:
    """Return a crisp Statistics Bar-Chart QIcon for the Statistics tab Edit Stats Columns button & dialog."""
    p = pal or {}
    is_light = str(p.get("key") or "").lower() == "daylight"
    if on_active and is_light:
        accent = "#bfdbfe"
        fg = "#ffffff"
    else:
        accent = str(p.get("accent") or "#60a5fa")
        fg = str(p.get("text_strong") or "#ffffff")
    return QIcon(_stats_bars_pixmap(accent, fg, size))
