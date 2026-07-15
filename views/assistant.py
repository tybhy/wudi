"""无敌AI — 助手页面

长期记忆对话窗口，复用 chat_component.py 的聊天组件。
额外特性：每次对话结束自动生成记忆摘要。
"""

import flet as ft
import database
import theme
from views.chat_component import ChatComponent


def build_assistant_view(page: ft.Page):
    """构建助手页面（ChatComponent 的薄包装）"""

    conv_id = "__assistant__"
    assistant_avatar = database.get_setting("assistant_avatar", "assistant.png")
    assistant_prompt = database.get_setting("assistant_prompt", "你是一个全能的AI助手，名叫'无敌'。")

    # 确保助手的对话记录存在
    with database.get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM conversations WHERE id=?", (conv_id,))
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO conversations (id, name, agent_avatar, system_prompt, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (conv_id, "助手", assistant_avatar, assistant_prompt,
                 database.now_str(), database.now_str()),
            )
            conn.commit()

    comp = ChatComponent(
        page=page,
        conv_id=conv_id,
        system_prompt=assistant_prompt,
        chat_name="助手",
        agent_avatar=assistant_avatar,
        show_node_panel=False,
        enable_memory=True,
    )
    return comp.build()
