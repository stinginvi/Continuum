"""原型的线性图标与正式版 Qt 组件。"""
from functools import lru_cache
import sqlite3
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QDialog, QHBoxLayout,
    QVBoxLayout, QComboBox, QLineEdit, QListWidget, QListWidgetItem, QMessageBox)

GRAY = "#596884"
BLUE = "#315BEA"
# 原生控件使用可缩放的线性图标。
PATHS = {
  "home": "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
  "history": "M3 11a9 9 0 1 1 2.6 7M3 4v7h7m2-4v5l3 2",
  "share": "M3 21v-2a5 5 0 0 1 5-5h4a5 5 0 0 1 5 5v2M10 3a4 4 0 1 0 .01 0M17 10l2 2 4-5",
  "branch": "M6 3v12m-3 3a3 3 0 1 0 6 0a3 3 0 0 0-6 0M15 6a3 3 0 1 0 6 0a3 3 0 0 0-6 0M18 9c0 6-9 4-9 9",
  "plus": "M5 12h14M12 5v14",
  "upload": "M12 15V3m-5 5 5-5 5 5M4 15v4q0 2 2 2h12q2 0 2-2v-4",
  "shield": "M12 2l8 3v6q0 7-8 11-8-4-8-11V5zM8.5 12l2.3 2.5 5-5",
  "check": "m5 12 5 5L20 7",
  "done": "M21 12a9 9 0 1 1-6-8.5M8 11l4 4 9-10",
  "file": "M6 2h8l5 5v15H5V2zM14 2v6h5M9 12h6M9 16h6",
  "clock": "M2 12a10 10 0 1 0 20 0a10 10 0 0 0-20 0M12 6v6l4 2",
  "edit": "M4 16l13-13 4 4L8 20l-5 1zM14 6l4 4",
  "info": "M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0M12 11v5m0-9v.2",
  "key": "M11 16a5 5 0 1 1-3-4L18 2h4v4h-3v3h-3z",
}


@lru_cache(maxsize=180)
def icon(name, color=GRAY, size=18):
    if name == 'brand':
        body = ('<path d="M20 7a9 9 0 1 0 0 10" stroke="#305BEC" stroke-width="3.2"/>'
                '<path d="M15 8a4.6 4.6 0 1 0 0 8l6-6" stroke="#7498FF" stroke-width="3"/>'
                '<path d="M15 16l6-6" stroke="#305BEC" stroke-width="3"/>')
    else:
        body = f'<path d="{PATHS[name]}"/>'
    xml = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    pix = QPixmap(size*2,size*2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(xml.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)



STYLE = """
QWidget { font: 14px "Microsoft YaHei UI"; color:#172945; }
QMainWindow, QDialog { background:#f5f7fb; }
QWidget#rail {background:#eef2fa; border-right:1px solid #dfe5ef}
QWidget#paper {background:white; border:1px solid #e0e6f0; border-radius:12px}
QLabel {background:transparent;}
QPushButton {background:white; border:1px solid #d8dfeb; border-radius:7px; padding:7px 13px; min-height:20px}
QPushButton:hover {background:#eef3ff;border-color:#a0b4f8}
QPushButton#primary {background:#315bea; color:white; border-color:#315bea; font-weight:600}
QPushButton#primary:hover {background:#234cd0}
QPushButton#nav {border:0; text-align:left; background:transparent; padding:10px 12px}
QPushButton#nav:hover, QPushButton#nav:checked {background:#dee7ff;color:#244ecf}
QPushButton#primary:disabled, QPushButton:disabled {color:#8595b1;background:#e6ebf4;border-color:#e6ebf4}
QLineEdit, QComboBox, QListWidget, QPlainTextEdit, QTableWidget {background:white;border:1px solid #dce2ed;border-radius:7px; padding:6px;selection-background-color:#bed5ff;selection-color:#152a58}
QPlainTextEdit {padding:11px; font-size:15px}
QLineEdit, QComboBox {min-height:22px}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {border-color:#6586f3}
QListWidget::item {padding:7px;border-radius:5px;}
QListWidget::item:hover {background:#f2f5fc}
QListWidget::item:selected {background:#e8eeff;color:#244ecf}
QCheckBox {spacing:7px; min-height:24px}
QTableWidget {padding:0px}
QHeaderView::section {background:#f0f4fc;border:0;padding:7px;color:#536786}
QSplitter::handle {background:transparent;}
"""


def label(text, size=14, color=GRAY, bold=False, wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    w.setStyleSheet(f"font-size:{size}px;color:{color};font-weight:{600 if bold else 400}")
    return w


def box(parent=None, pad=0, gap=12, horizontal=False):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(gap)
    return layout


def row(*items):
    layout = box(horizontal=True, gap=9)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        else:
            layout.addWidget(item)
    return layout


def panel(name="paper"):
    frame = QWidget()
    frame.setAttribute(Qt.WA_StyledBackground)
    frame.setObjectName(name)
    return frame


def safe(parent, fn):
    def run(*_):
        try:
            return fn()
        except sqlite3.IntegrityError:
            reason = "名称重复或记录关系不符合要求，请检查当前项目和来源。"
        except (ValueError, OSError, sqlite3.Error) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "文件或资料库无法读写，请检查位置、权限和剩余空间。"
        except Exception:
            reason = "本次操作未完成，请检查 Windows 账户与本地运行环境后重试。"
        QMessageBox.warning(parent, "操作未完成", reason)
    return run


def button(text, fn, symbol="", role=""):
    w = QPushButton(text)
    w.setAutoDefault(False)
    w.setObjectName(role)
    if symbol:
        w.setIcon(icon(symbol, "#ffffff" if role == "primary" else BLUE))
    w.clicked.connect(safe(w, fn))
    return w


def fill(combo, choices, selected=None):
    old = combo.blockSignals(True)
    combo.clear()
    for key, title in choices.items():
        combo.addItem(title, key)
    idx = combo.findData(selected)
    if idx >= 0:
        combo.setCurrentIndex(idx)
    combo.blockSignals(old)


def combo(choices):
    w = QComboBox()
    w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    w.setMinimumContentsLength(8)
    fill(w, choices)
    return w


def checks(choices, selected=()):
    w = QListWidget()
    for key, title in choices.items():
        item = QListWidgetItem(title, w)
        item.setData(Qt.UserRole, key)
        item.setCheckState(Qt.Checked if key in selected else Qt.Unchecked)
    return w


def checked(w):
    return frozenset(w.item(i).data(Qt.UserRole) for i in range(w.count())
                     if w.item(i).checkState() == Qt.Checked)


class Sheet(QDialog):
    def __init__(self, parent, title, width=640, height=460):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(width, height)
        self.area = box(self, 22)
        self.area.addWidget(label(title, 21, "#192b48", True))

    def actions(self, title, fn):
        self.apply = button(title, fn, role="primary")
        self.area.addLayout(row(None, button("取消", self.reject), self.apply))


def ask(parent, title, caption):
    sheet = Sheet(parent, title, 420, 185)
    field = QLineEdit()
    field.setPlaceholderText(caption)
    field.setMaxLength(90)
    sheet.area.addWidget(field)
    sheet.actions("创建", sheet.accept)
    field.returnPressed.connect(sheet.accept)
    if sheet.exec():
        return field.text()
