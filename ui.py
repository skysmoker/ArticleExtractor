"""Графический интерфейс приложения Article Extractor.

Содержит главное окно, фоновый воркер загрузки (``QThread``) и логику
кнопок, вкладок и строки состояния.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import extractor
from appinfo import APP_VERSION, COPYRIGHT


class LoadWorker(QThread):
    """Фоновый поток загрузки и извлечения статьи."""

    success = pyqtSignal(object)  # ArticleResult
    error = pyqtSignal(str)       # текст ошибки

    def __init__(self, url: str, parent=None) -> None:
        super().__init__(parent)
        self._url = url

    def run(self) -> None:  # noqa: D102
        try:
            html = extractor.fetch_html(self._url)
            result = extractor.extract_article(html)
        except extractor.ExtractionError as exc:
            self.error.emit(str(exc))
        except Exception as exc:  # защита интерфейса от любых сбоев
            self.error.emit(f"Неожиданная ошибка: {exc}")
        else:
            self.success.emit(result)


class MainWindow(QMainWindow):
    """Главное окно приложения."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Article Extractor")
        self.resize(1020, 720)
        self.setMinimumSize(720, 480)

        self._worker: LoadWorker | None = None
        self._result: extractor.ArticleResult | None = None
        self._busy = False

        self._build_ui()
        self._set_busy(False)

    # ------------------------------------------------------------------ UI --

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(20, 18, 20, 14)
        root.setSpacing(14)

        root.addLayout(self._build_top_bar())
        root.addWidget(self._build_tabs(), stretch=1)
        root.addLayout(self._build_bottom_bar())
        root.addWidget(self._build_footer())

        self._build_status_bar()

    def _build_top_bar(self) -> QHBoxLayout:
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Вставьте ссылку на статью...")
        self.url_input.setClearButtonEnabled(True)
        self.url_input.returnPressed.connect(self.start_extraction)
        self.url_input.textChanged.connect(self._update_button_states)

        self.paste_button = QPushButton("Вставить")
        self.paste_button.setObjectName("accentSecondary")
        self.paste_button.clicked.connect(self.paste_and_extract)

        self.extract_button = QPushButton("Извлечь")
        self.extract_button.setObjectName("accent")
        self.extract_button.clicked.connect(self.start_extraction)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(self.url_input, stretch=1)
        bar.addWidget(self.paste_button)
        bar.addWidget(self.extract_button)
        return bar

    def _build_tabs(self) -> QTabWidget:
        self.tabs = QTabWidget()

        self.reader = QTextBrowser()
        self.reader.setOpenLinks(True)
        self.reader.setOpenExternalLinks(True)
        self.reader.setObjectName("reader")
        self.tabs.addTab(self.reader, "Чтение")

        self.html_editor = QPlainTextEdit()
        self.html_editor.setReadOnly(True)
        self.html_editor.setObjectName("code")
        self.html_editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        font = QFont()
        font.setFamilies(["JetBrains Mono", "Consolas", "Courier New"])
        font.setPointSize(11)
        self.html_editor.setFont(font)
        self.tabs.addTab(self.html_editor, "HTML-код")

        return self.tabs

    def _build_bottom_bar(self) -> QHBoxLayout:
        self.links_checkbox = QCheckBox("Сохранять ссылки")
        self.links_checkbox.setChecked(True)
        self.links_checkbox.setObjectName("linksCheck")
        self.links_checkbox.stateChanged.connect(self._on_links_toggled)

        self.copy_html_button = QPushButton("Копировать HTML")
        self.copy_html_button.clicked.connect(self.copy_html)

        self.copy_text_button = QPushButton("Копировать текст")
        self.copy_text_button.clicked.connect(self.copy_text)

        self.save_button = QPushButton("Сохранить .html")
        self.save_button.clicked.connect(self.save_html)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(self.links_checkbox)
        bar.addWidget(self.copy_html_button)
        bar.addWidget(self.copy_text_button)
        bar.addWidget(self.save_button)
        bar.addStretch(1)
        return bar

    def _build_footer(self) -> QLabel:
        footer = QLabel(f"{COPYRIGHT} • v{APP_VERSION}")
        footer.setObjectName("copyright")
        footer.setAlignment(Qt.AlignmentFlag.AlignRight)
        return footer

    def _build_status_bar(self) -> None:
        self.status_label = QLabel("Готово")
        self.statusBar().addWidget(self.status_label)

        self.progress = QProgressBar()
        self.progress.setObjectName("progress")
        self.progress.setRange(0, 0)  # неопределённый (индикатор процесса)
        self.progress.setFixedWidth(140)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)

    # ------------------------------------------------------------- actions --

    def _current_url(self) -> str:
        return self.url_input.text().strip()

    def start_extraction(self) -> None:
        """Запустить извлечение по URL из поля ввода."""
        url = self._current_url()
        if not url:
            self._set_status("Вставьте ссылку на статью.", error=True)
            self.url_input.setFocus()
            return
        self._run_extraction(url)

    def paste_and_extract(self) -> None:
        """Вставить URL из буфера обмена и сразу запустить извлечение."""
        clipboard = QApplication.clipboard().text().strip()
        if clipboard:
            self.url_input.setText(clipboard)
        self.start_extraction()

    def _run_extraction(self, url: str) -> None:
        self._set_busy(True)
        self._set_status(f"Загрузка: {url}")

        self._worker = LoadWorker(url)
        self._worker.success.connect(self._on_success)
        self._worker.error.connect(self._on_error)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    # ------------------------------------------------------------ handlers --

    def _on_success(self, result: extractor.ArticleResult) -> None:
        self._result = result
        self._render_result()
        self.tabs.setCurrentIndex(0)

        words = result.word_count
        links_note = "" if self.links_checkbox.isChecked() else " · без ссылок"
        self._set_status(
            f"Готово · {result.char_count} символов · {words} "
            f"{_plural(words, 'слово', 'слова', 'слов')}{links_note}"
        )

    def _current_html(self) -> str:
        """HTML с учётом чекбокса «Сохранять ссылки»."""
        if self._result is None:
            return ""
        if self.links_checkbox.isChecked():
            return self._result.html
        return extractor.without_links(self._result.html)

    def _render_result(self) -> None:
        """Перерисовать обе вкладки из текущего результата."""
        if self._result is None:
            return
        html = self._current_html()
        self.reader.setHtml(
            extractor.reading_html(self._result.title, html, dark=True)
        )
        self.html_editor.setPlainText(html)

    def _on_links_toggled(self, _state: int) -> None:
        if self._result is None:
            return
        self._render_result()
        self._set_status(
            "Ссылки включены" if self.links_checkbox.isChecked() else "Ссылки скрыты"
        )

    def _on_error(self, message: str) -> None:
        self._set_status(message, error=True)

    def _on_worker_finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        self._set_busy(False)

    def copy_html(self) -> None:
        if self._result is None:
            self._set_status("Сначала извлеките статью.", error=True)
            return
        QApplication.clipboard().setText(self._current_html())
        self._set_status("Скопировано")

    def copy_text(self) -> None:
        if self._result is None:
            self._set_status("Сначала извлеките статью.", error=True)
            return
        QApplication.clipboard().setText(self._result.text)
        self._set_status("Скопировано")

    def save_html(self) -> None:
        if self._result is None:
            self._set_status("Сначала извлеките статью.", error=True)
            return

        default_name = _slugify(self._result.title) or "article"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить HTML",
            f"{default_name}.html",
            "HTML файл (*.html)",
        )
        if not path:
            return

        document = extractor.build_standalone_html(
            self._result.title, self._current_html()
        )
        try:
            Path(path).write_text(document, encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось сохранить файл:\n{exc}")
            self._set_status("Ошибка сохранения", error=True)
            return

        self._set_status(f"Сохранено: {path}")

    # --------------------------------------------------------------- state --

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.url_input.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self.paste_button.setEnabled(False)
            self.extract_button.setEnabled(False)
            self.extract_button.setText("Загрузка…")
        else:
            self.extract_button.setText("Извлечь")
            self._update_button_states()

    def _update_button_states(self) -> None:
        """Активность кнопок по наличию текста в поле URL (кроме загрузки)."""
        if self._busy:
            return
        has_url = bool(self.url_input.text().strip())
        self.paste_button.setEnabled(not has_url)
        self.extract_button.setEnabled(has_url)

    def _set_status(self, text: str, *, error: bool = False) -> None:
        self.status_label.setText(text)
        color = "#e5534b" if error else "#adbac7"
        self.status_label.setStyleSheet(f"color: {color};")
        if not error:
            self.statusBar().showMessage(text, 2500)


def _plural(number: int, one: str, few: str, many: str) -> str:
    """Русская плюрализация: 1 слово, 2 слова, 5 слов."""
    number = abs(number) % 100
    if 11 <= number <= 14:
        return many
    last = number % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


def _slugify(title: str) -> str:
    """Безопасное имя файла из заголовка (для диалога сохранения)."""
    slug = "".join(
        ch if ch.isalnum() or ch in " _-" else "-" for ch in title.strip()
    )
    slug = "-".join(part for part in slug.split() if part)
    return slug.strip("-_")[:60]
