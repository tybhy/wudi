# 验证程序：证明 PyQt6 能完全控制右键菜单 + 划词浮条
# 运行：在项目目录执行  python test_pyqt_selection.py
import sys
from PyQt6.QtWidgets import (QApplication, QMainWindow, QTextBrowser, QMenu,
                             QWidget, QPushButton, QHBoxLayout, QMessageBox, QLabel)
from PyQt6.QtCore import Qt, QPoint, pyqtSignal
from PyQt6.QtGui import QTextCursor


# 自定义正文控件：鼠标松手时才发信号（避免浮条抢鼠标打断拖选）
class ChatBrowser(QTextBrowser):
    selectionFinished = pyqtSignal()  # 拖选结束（松开左键）

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        # 左键松开 → 一次拖选结束，通知外部决定是否显示浮条
        self.selectionFinished.emit()

# 示例 AI 回复文字（模拟聊天区一段可选中的内容）
SAMPLE = (
    "注意力机制（Attention）是Transformer模型的核心。它让模型在处理每个词时，"
    "都能直接“看到”输入序列里其他所有词，并给它们分配不同的重要性权重，"
    "而不是像循环网络那样只能一步步传递信息。这样模型就能更好地捕捉长距离依赖关系。"
)


class Demo(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PyQt 划词验证（不要 Select all）")
        self.resize(720, 520)

        # 顶部说明
        tip = QLabel("测试1（左键）：拖选下面文字 → 松手后浮出工具条（翻译/解释/追问/复制，作用于选中字）\n"
                     "测试2（右键）：在文字上点右键 → 弹『消息菜单』（复制整段/分叉/编辑/删除，无系统 Select all）；右键不需选中文字")
        tip.setStyleSheet("padding:8px;background:#e6f4ff;")

        # 聊天正文区（可选中文字）
        self.browser = ChatBrowser()
        self.browser.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)  # 关键：接管右键
        self.browser.customContextMenuRequested.connect(self.show_menu)            # 只弹我们的菜单
        self.browser.selectionChanged.connect(self.on_selection)                   # 拖动中：只缓存选中字
        self.browser.selectionFinished.connect(self.on_selection_done)            # 松手后：才弹浮条
        self.browser.setText(SAMPLE)
        self.setCentralWidget(self.browser)

        # 缓存当前选中字（失焦也不怕）
        self._sel = ""

        # 浮条：独立小窗，跟随选中位置
        self.toolbar = QWidget()
        self.toolbar.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Popup)
        self.toolbar.setStyleSheet("background:#fffbe6;border:1px solid #faad14;border-radius:6px;")
        lay = QHBoxLayout(self.toolbar)
        lay.setContentsMargins(4, 4, 4, 4)
        for txt, fn in [("🌐翻译", self.act_translate),
                        ("💡解释", self.act_explain),
                        ("↩追问", self.act_ask),
                        ("📋复制", self.act_copy)]:
            b = QPushButton(txt)
            b.clicked.connect(fn)
            lay.addWidget(b)
        self.toolbar.hide()

    # 取当前选中文字
    def selected_text(self):
        return self.browser.textCursor().selectedText().strip()

    # ===== 测试2：右键菜单（消息级操作，作用于整条消息，不是划词翻译）=====
    def show_menu(self, pos):
        menu = QMenu(self)
        a_copy = menu.addAction("📋 复制整段")
        menu.addSeparator()
        a_fork = menu.addAction("🔀 分叉本条")
        a_edit = menu.addAction("✏ 编辑本条")
        a_del = menu.addAction("🗑 删除本条")
        action = menu.exec(self.browser.mapToGlobal(pos))
        if action == a_copy:
            cb = QApplication.clipboard()
            cb.setText(SAMPLE)
            QMessageBox.information(self, "复制", "已复制整段到剪贴板")
        elif action == a_fork:
            QMessageBox.information(self, "分叉（演示）", "将把本条消息复制为新对话分支")
        elif action == a_edit:
            QMessageBox.information(self, "编辑（演示）", "将打开本条消息的编辑框")
        elif action == a_del:
            QMessageBox.information(self, "删除（演示）", "将删除本条消息")

    # ===== 测试1：左键划词 → 浮条 =====
    # 拖动过程中：只更新缓存，绝不弹浮条（浮条是 Popup，会抢鼠标打断拖选）
    def on_selection(self):
        self._sel = self.selected_text()

    # 鼠标松手后：一次拖选真正结束，这时才决定弹不弹浮条
    def on_selection_done(self):
        sel = self.selected_text()
        self._sel = sel
        if sel:
            rect = self.browser.cursorRect(self.browser.textCursor())
            gpos = self.browser.viewport().mapToGlobal(rect.bottomRight())
            self.toolbar.move(gpos)
            self.toolbar.show()
        else:
            self.toolbar.hide()

    # ===== 四个动作（演示用，只显示拿到了什么）=====
    def act_translate(self):
        QMessageBox.information(self, "翻译（演示）",
                                f"选中内容：\n{self._sel}\n\n（这里会单独调模型翻译，不进对话）")

    def act_explain(self):
        QMessageBox.information(self, "解释（演示）",
                                f"选中内容：\n{self._sel}\n\n（这里会单独调模型解释，不进对话）")

    def act_ask(self):
        QMessageBox.information(self, "追问（演示）",
                                f"选中内容：\n{self._sel}\n\n（这里会把选中字填进输入框发正式对话）")

    def act_copy(self):
        cb = QApplication.clipboard()
        cb.setText(self._sel)
        QMessageBox.information(self, "复制", "已复制到剪贴板")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Demo()
    w.show()
    sys.exit(app.exec())
