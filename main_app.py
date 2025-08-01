import sys
import asyncio
import re
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QTextBrowser, QMessageBox,
    QMenu
)
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QUrl, QPoint
from PyQt6.QtGui import QPalette, QColor, QIntValidator, QTextCursor, QDesktopServices, QContextMenuEvent, QMouseEvent

from qasync import QEventLoop

# Import the modified parser logic
from wallapop_parser import parse_wallapop

# Custom Stream for redirecting print to QTextEdit
class TextEditStream(QObject):
    new_text = pyqtSignal(str)

    def write(self, text):
        self.new_text.emit(str(text))
        QApplication.processEvents() # Process events to update GUI immediately

    def flush(self):
        pass

class CustomTextBrowser(QTextBrowser):
    """
    Custom QTextBrowser to override mouse click behavior.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        # Отключаем стандартное поведение для внешних ссылок
        self.setOpenExternalLinks(False)
        # Отключаем стандартную политику контекстного меню, будем обрабатывать вручную
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

    def mousePressEvent(self, event: QMouseEvent):
        # Получаем позицию клика в координатах виджета
        pos = event.pos()
        # Получаем URL под курсором в момент клика
        url = self.anchorAt(pos)

        if url: # Если клик был по ссылке
            if event.button() == Qt.MouseButton.LeftButton:
                # Левый клик по ссылке вызывает контекстное меню
                self.parent().show_context_menu_for_left_click(pos)
                event.accept() # Принимаем событие, чтобы оно не передавалось дальше
                return
            elif event.button() == Qt.MouseButton.RightButton:
                # Правый клик по ссылке игнорируется (ничего не происходит)
                event.accept() # Принимаем событие, чтобы оно не передавалось дальше
                return
        
        # Для остальных кликов (не по ссылке, или другие кнопки)
        # и для кликов правой кнопкой мыши не по ссылке,
        # оставляем стандартное поведение.
        # Если вы хотите, чтобы правый клик НИКОГДА ничего не делал,
        # даже вне ссылок, раскомментируйте event.accept() ниже:
        # if event.button() == Qt.MouseButton.RightButton:
        #     event.accept()
        #     return
        super().mousePressEvent(event) # Передаем событие для стандартной обработки (например, выделение текста)


class WallapopApp(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()
        self.apply_dark_theme()
        self.running_task = None
        self.stop_parsing_flag = asyncio.Event() # Event to signal stopping the parser

        # Redirect stdout to our custom stream
        self.output_stream = TextEditStream()
        self.output_stream.new_text.connect(self.append_output)
        sys.stdout = self.output_stream

    def init_ui(self):
        self.setWindowTitle("Wallapop Parser")
        self.setGeometry(100, 100, 800, 600)

        main_layout = QVBoxLayout()

        # Input fields
        input_layout = QHBoxLayout()
        self.url_label = QLabel("Ссылка на категорию Wallapop:")
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("Например: https://es.wallapop.com/app/search?category_ids=123")
        input_layout.addWidget(self.url_label)
        input_layout.addWidget(self.url_input)
        main_layout.addLayout(input_layout)

        min_views_layout = QHBoxLayout()
        self.min_views_label = QLabel("Минимальное количество просмотров:")
        self.min_views_input = QLineEdit()
        self.min_views_input.setPlaceholderText("Например: 100")
        self.min_views_input.setValidator(QIntValidator()) # Ensure only integers
        min_views_layout.addWidget(self.min_views_label)
        min_views_layout.addWidget(self.min_views_input)
        main_layout.addLayout(min_views_layout)

        # Buttons
        button_layout = QHBoxLayout()
        self.start_button = QPushButton("Начать парсинг")
        self.start_button.clicked.connect(self.start_parsing)
        button_layout.addWidget(self.start_button)

        self.stop_button = QPushButton("Остановить парсинг")
        self.stop_button.clicked.connect(self.stop_parsing)
        self.stop_button.setEnabled(False) # Disable initially
        button_layout.addWidget(self.stop_button)

        main_layout.addLayout(button_layout)

        # Spinner/Status label
        self.status_label = QLabel("Готов к работе")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(self.status_label)

        # Output area - ИСПОЛЬЗУЕМ НАШ КЛАСС CustomTextBrowser
        self.output_text_edit = CustomTextBrowser(self) # Передаем self как родителя
        self.output_text_edit.setReadOnly(True)
        
        main_layout.addWidget(self.output_text_edit)

        self.setLayout(main_layout)

    def apply_dark_theme(self):
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(53, 53, 53))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor(53, 53, 53))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.Text, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.Button, QColor(53, 53, 53))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.BrightText, QColor(255, 0, 0))
        palette.setColor(QPalette.ColorRole.Link, QColor(42, 130, 218)) # Blue for links
        palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(0, 0, 0))
        self.setPalette(palette)

        # Apply stylesheet for more granular control
        self.setStyleSheet("""
            QWidget {
                background-color: #353535;
                color: #FFFFFF;
            }
            QLineEdit, QTextBrowser {
                background-color: #191919;
                color: #FFFFFF;
                border: 1px solid #555555;
                padding: 5px;
            }
            QPushButton {
                background-color: #4CAF50; /* Green for Start */
                color: white;
                padding: 10px 20px;
                border: none;
                border-radius: 5px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
            QPushButton#stopButton { /* Specific ID for stop button if needed */
                background-color: #F44336; /* Red for Stop */
            }
            QPushButton#stopButton:hover {
                background-color: #da190b;
            }
            QLabel {
                color: #FFFFFF;
            }
            a { /* Style for links in QTextBrowser */
                color: #2196F3; /* Blue for clickable links */
                text-decoration: underline;
            }
        """)
        # Set object names for specific button styling if needed
        self.stop_button.setObjectName("stopButton")

    def append_output(self, text):
        scrollbar = self.output_text_edit.verticalScrollBar()
        was_at_bottom = scrollbar.value() == scrollbar.maximum()
    
        # Сохраняем текущую позицию скролла
        previous_scroll_value = scrollbar.value()
    
        # Вставляем текст
        cursor = self.output_text_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertHtml(text)
        self.output_text_edit.setTextCursor(cursor)
    
        # Принудительно восстанавливаем позицию скролла, если пользователь не был внизу
        if was_at_bottom:
            self.output_text_edit.ensureCursorVisible()
        else:
            # Восстанавливаем ту же позицию, чтобы не сбивался скролл
            scrollbar.setValue(previous_scroll_value)



    def show_context_menu_for_left_click(self, pos: QPoint):
        """
        Shows the context menu when a left click occurs on a link.
        """
        url_str = self.output_text_edit.anchorAt(pos) # Получаем URL как строку
        
        if url_str: # Если клик был по ссылке
            menu = QMenu(self)
            open_action = menu.addAction("Открыть ссылку в браузере")
            copy_action = menu.addAction("Копировать ссылку")

            # Отображаем меню в глобальных координатах
            action = menu.exec(self.output_text_edit.mapToGlobal(pos))

            if action == open_action:
                QDesktopServices.openUrl(QUrl(url_str)) # Открываем ссылку во внешнем браузере
            elif action == copy_action:
                clipboard = QApplication.clipboard()
                clipboard.setText(url_str) # Копируем URL в буфер обмена
                # Уведомление удалено


    def update_spinner_status(self, text):
        self.status_label.setText(text)

    async def _run_parser(self):
        url = self.url_input.text().strip()
        min_views_str = self.min_views_input.text().strip()

        if not url:
            QMessageBox.warning(self, "Ошибка ввода", "Пожалуйста, введите ссылку на категорию Wallapop.")
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.update_spinner_status("Готов к работе")
            return

        try:
            min_views = int(min_views_str)
        except ValueError:
            QMessageBox.warning(self, "Ошибка ввода", "Минимальное количество просмотров должно быть числом.")
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.update_spinner_status("Готов к работе")
            return

        self.output_text_edit.clear()
        # !!!! ИЗМЕНЕНО: Отправляем HTML для статусных сообщений !!!!
        self.append_output("<p>Начинаем парсинг...</p>")
        self.start_button.setEnabled(False) # Disable start button while parsing
        self.stop_button.setEnabled(True)    # Enable stop button
        self.stop_parsing_flag.clear()       # Ensure the stop flag is clear

        try:
            await parse_wallapop(
                url,
                min_views,
                output_callback=self.append_output,
                spinner_update_callback=self.update_spinner_status,
                stop_event=self.stop_parsing_flag # Pass the stop event
            )
            if self.stop_parsing_flag.is_set():
                self.append_output("<br><p>Парсинг остановлен пользователем.</p><br>") # Изменено на HTML
            else:
                self.append_output("<br><p>Парсинг завершен.</p><br>") # Изменено на HTML
        except asyncio.CancelledError:
            self.append_output("<br><p>Парсинг отменен.</p><br>") # Изменено на HTML
        except Exception as e:
            self.append_output(f"<br><p>[!!!] Произошла ошибка: {e}</p><br>") # Изменено на HTML
        finally:
            self.start_button.setEnabled(True) # Re-enable start button
            self.stop_button.setEnabled(False) # Disable stop button
            self.update_spinner_status("Парсинг завершен" if not self.stop_parsing_flag.is_set() else "Парсинг остановлен")
            self.running_task = None # Clear the task reference

    def start_parsing(self):
        if self.running_task and not self.running_task.done():
            QMessageBox.information(self, "Уведомление", "Парсинг уже запущен.")
            return
        self.running_task = asyncio.create_task(self._run_parser())

    def stop_parsing(self):
        if self.running_task and not self.running_task.done():
            self.stop_parsing_flag.set() # Set the event to signal the parser to stop
            self.update_spinner_status("Запрос на остановку парсинга...")
            self.stop_button.setEnabled(False) # Disable stop button immediately


if __name__ == "__main__":
    app = QApplication(sys.argv)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    window = WallapopApp()
    window.show()

    with loop:
        sys.exit(loop.run_forever())