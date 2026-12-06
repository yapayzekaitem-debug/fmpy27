# language: Python 3.11+, file: logic/qt_ui/__init__.py, target: Native PySide6 application launcher for FMPY27
from __future__ import annotations

import sys
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmapCache
from PySide6.QtWidgets import QApplication

from qt_ui.main_window import ScoutMainWindow
from qt_ui.theme import clear_pixmap_caches


def run_qt_app(state: Any) -> int:
    """Launch the standalone native PySide6 desktop window directly against AnalyzerState."""
    app = QApplication.instance()
    created = app is None
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(sys.argv[:1])
    app.aboutToQuit.connect(clear_pixmap_caches)
    app.setStyle("Fusion")  # Eliminates Windows 11 native QStyleAnimation 60fps timers & matches dark QSS cleanly
    app.setApplicationName("FMPY27")
    app.setOrganizationName("FMPY27")
    app.setCursorFlashTime(0)  # Solid caret — eliminates 500ms idle repaint timers (0.0% idle CPU)
    for eff in (
        Qt.UIEffect.UI_AnimateMenu,
        Qt.UIEffect.UI_FadeMenu,
        Qt.UIEffect.UI_AnimateCombo,
        Qt.UIEffect.UI_AnimateTooltip,
        Qt.UIEffect.UI_FadeTooltip,
    ):
        QApplication.setEffectEnabled(eff, False)
    QPixmapCache.setCacheLimit(1024)  # 1 MB cap keeps memory flat across long scouting sessions

    win = ScoutMainWindow(state, app)
    screen = app.primaryScreen()
    if screen is not None:
        avail = screen.availableGeometry()
        if avail.width() <= 1600:
            win.showMaximized()
        else:
            win.resize(min(1600, int(avail.width() * 0.90)), min(960, int(avail.height() * 0.90)))
            win.show()
    else:
        win.show()
    if created:
        return int(app.exec())
    return 0
