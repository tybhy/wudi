"""无敌AI — 新建对话页面 + 聊天窗口

包含：新建对话页面（直接渲染在内容区，不是弹窗）、聊天窗口视图（已委托给 chat_component.ChatComponent）。
"""

import flet as ft
import theme
import database
from views.chat_component import ChatComponent


# ================================================================
# 直接创建对话（点击「新建对话」时调用，不再弹填写表单）
# ================================================================

def create_new_conversation(page: ft.Page) -> str:
    """直接新建一个默认对话并返回其 ID（默认名称「新对话」、默认头像、空人设）。

    名称 / 头像 / 人设 / 系统提示词 改在聊天窗口内的「对话设置」折叠区完成，
    修改后实时写入数据库。
    """
    conv_id = database.new_id()
    now = database.now_str()

    with database.get_db_context() as conn:
        col, row = database.find_empty_grid_slot(conn)
        conn.execute(
            """INSERT INTO conversations
               (id, name, agent_avatar, system_prompt, card_col, card_row,
                card_width, card_height, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (conv_id, "新对话", "default.png", "", col, row, 1, 1, now, now),
        )
        conn.commit()

    return conv_id


# ================================================================
# 聊天窗口视图（精简为 ChatComponent 的薄包装）
# ================================================================

def build_chat_view(page: ft.Page, conversation_id: str):
    """构建聊天窗口视图"""

    with database.get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name, agent_avatar, system_prompt FROM conversations WHERE id=?",
                       (conversation_id,))
        row = cursor.fetchone()

    if not row:
        return ft.Container(content=ft.Text("对话不存在"), alignment=ft.Alignment(0, 0), expand=True)

    # 关键：对话自身没写人设（新建对话默认空）时，继承全局「助手人设」设置，
    # 否则会掉到 ai_client 的硬编码兜底 '你是一个全能的 AI 助手。'，
    # 导致在「设置」里改了人设、普通对话却毫无反应。
    default_prompt = database.get_setting(
        "assistant_prompt", "你是一个全能的AI助手，名叫'无敌'。")
    comp = ChatComponent(
        page=page,
        conv_id=conversation_id,
        system_prompt=row[2] or default_prompt,
        chat_name=row[0],
        agent_avatar=row[1] or "default.png",
        show_node_panel=True,
        enable_memory=False,
    )
    return comp.build()
