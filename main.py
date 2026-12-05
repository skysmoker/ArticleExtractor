"""Точка входа приложения Article Extractor.

Запускает приложение и применяет глобальную тёмную тему (QSS).
"""

from __future__ import annotations

import ctypes
import os
import sys

from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import QApplication

from appinfo import APP_NAME, APP_USER_MODEL_ID, APP_VERSION
from ui import MainWindow


def _resource_path(relative: str) -> str:
    """Путь к ресурсу с учётом распаковки PyInstaller (``sys._MEIPASS``)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, relative)


def _set_app_user_model_id() -> None:
    """Уникальный AppUserModelID, чтобы Windows не группировал окно под Python."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:  # noqa: BLE001
        pass

APP_STYLESHEET = """
QWidget {
    background: #1b1f24;
    color: #e6e8eb;
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    font-size: 13px;
}

QMainWindow, QWidget#central {
    background: #16191d;
}

QLineEdit {
    background: #23272e;
    border: 1px solid #333a42;
    border-radius: 8px;
    padding: 10px 12px;
    color: #e6e8eb;
    selection-background-color: #316dca;
}
QLineEdit:focus {
    border: 1px solid #316dca;
}
QLineEdit:disabled {
    color: #6e7681;
    background: #1e2227;
}

QPushButton {
    background: #2a3138;
    border: 1px solid #3a424b;
    border-radius: 8px;
    padding: 9px 16px;
    color: #e6e8eb;
}
QPushButton:hover { background: #323a42; }
QPushButton:pressed { background: #23282e; }
QPushButton:disabled { color: #6e7681; background: #1e2227; }

QPushButton#accent {
    background: #316dca;
    border: 1px solid #316dca;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#accent:hover { background: #3b7bdc; }
QPushButton#accent:disabled { background: #24344d; color: #7d8ba3; border-color: #24344d; }

QPushButton#accentSecondary {
    border: 1px solid #4a5663;
    background: #23272e;
}

QCheckBox {
    color: #cdd3da;
    background: transparent;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #4a5663;
    border-radius: 4px;
    background: #23272e;
}
QCheckBox::indicator:hover { border-color: #6cb6ff; }
QCheckBox::indicator:checked {
    background: #316dca;
    border-color: #316dca;
}

QLabel#copyright {
    color: #6e7681;
    font-size: 11px;
    background: transparent;
    padding: 2px 2px 0 2px;
}

QTabWidget::pane {
    border: 1px solid #2d343c;
    border-radius: 8px;
    background: #16191d;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #9aa4b2;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}
QTabBar::tab:selected {
    background: #23272e;
    color: #e6e8eb;
}
QTabBar::tab:hover:!selected { color: #cdd3da; }

QTextBrowser#reader {
    background: #16191d;
    border: none;
}

QPlainTextEdit#code {
    background: #14171b;
    border: none;
    color: #d5dbe1;
    selection-background-color: #316dca;
}

QStatusBar {
    background: #16191d;
    color: #adbac7;
    border-top: 1px solid #2d343c;
}
QStatusBar QLabel {
    color: #adbac7;
    background: transparent;
    padding-left: 2px;
}

QProgressBar#progress {
    background: #23272e;
    border: 1px solid #333a42;
    border-radius: 8px;
}
QProgressBar#progress::chunk {
    background: #316dca;
    border-radius: 8px;
}

QScrollBar:vertical {
    background: #16191d;
    width: 12px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #3a424b;
    border-radius: 6px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: #4a5663; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal {
    background: #16191d;
    height: 12px;
    margin: 0;
}
QScrollBar::handle:horizontal {
    background: #3a424b;
    border-radius: 6px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: #4a5663; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
"""


def _log_path(name: str) -> str:
    """Путь к лог-файлу самопроверки (можно переопределить через AE_LOG)."""
    import os
    import tempfile

    override = os.environ.get("AE_LOG")
    if override:
        return override
    return os.path.join(tempfile.gettempdir(), name)


def _selftest() -> int:
    """Скрытый режим самопроверки собранной сборки (offline).

    Запускается флагом ``--selftest``, извлекает статью из встроенного HTML
    (без сети) и пишет результат в лог-файл. Нужен для проверки
    работоспособности frozen-сборки PyInstaller.
    """
    import extractor

    sample = (
        "<html><head><title>Self Test Title</title></head><body><article>"
        "<h1>Self Test Title</h1>"
        "<p>Первый абзац с <b>жирным</b> и <i>курсивом</i> и "
        '<a href="https://example.com/s">ссылкой</a>.</p>'
        "<h2>Подзаголовок</h2>"
        "<ul><li>один</li><li>два</li></ul>"
        "<blockquote>цитата</blockquote>"
        "</article></body></html>"
    )
    log_path = _log_path("article_extractor_selftest.log")
    try:
        res = extractor.extract_article(sample)
        no_links = extractor.without_links(res.html)
        checks = {
            "title": res.title == "Self Test Title",
            "html_has_p": "<p>" in res.html,
            "html_has_strong": "<strong>жирным</strong>" in res.html,
            "html_has_list": "<ul>" in res.html and "<li>один</li>" in res.html,
            "html_newlines": "\n<h2>" in res.html,
            "html_has_link": (
                '<a href="https://example.com/s">ссылкой</a>' in res.html
            ),
            "links_strippable": (
                "example.com" not in no_links and "ссылкой" in no_links
            ),
            "text_has_quote": "цитата" in res.text,
            "counts_positive": res.char_count > 0 and res.word_count > 0,
        }
        ok = all(checks.values())
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"OK={ok}\n")
            fh.write(f"TITLE={res.title}\n")
            fh.write(f"HTML={res.html}\n")
            fh.write(f"TEXT={res.text}\n")
            fh.write(f"CHECKS={checks}\n")
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"ERROR={type(exc).__name__}: {exc}\n")
        return 2


def _selftest_net(url: str) -> int:
    """Скрытый режим сетевой самопроверки frozen-сборки (``--selftest-net``)."""
    import extractor

    log_path = _log_path("article_extractor_net.log")
    try:
        html = extractor.fetch_html(url)
        res = extractor.extract_article(html)
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"OK=True\nURL={url}\nTITLE={res.title}\n")
            fh.write(f"CHARS={res.char_count}\nWORDS={res.word_count}\n")
            fh.write(f"HTML_HEAD={res.html[:120]}\n")
        return 0
    except Exception as exc:  # noqa: BLE001
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"ERROR={type(exc).__name__}: {exc}\n")
        return 2


def main() -> int:
    if "--selftest" in sys.argv:
        return _selftest()
    if "--selftest-net" in sys.argv:
        idx = sys.argv.index("--selftest-net")
        url = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else "https://example.com"
        return _selftest_net(url)

    _set_app_user_model_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("SkySmoker")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)

    icon_path = _resource_path("assets/app.ico")
    if os.path.exists(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    font = QFont()
    font.setFamilies(["Segoe UI", "Inter", "system-ui"])
    font.setPointSize(10)
    app.setFont(font)

    window = MainWindow()
    if os.path.exists(icon_path):
        window.setWindowIcon(QIcon(icon_path))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
