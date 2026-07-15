"""划词/右键能力探针 —— 独立最小测试，用来定位「选中浮条 / 右键菜单」到底行不行。

直接运行：  python test_selection.py

窗口里有两块测试，请按提示操作，把「结果区」显示的内容截图或抄给 AI：
  测试1：拖选下面第一段文字，看「结果区」有没有变化、显示的选中文字对不对。
  测试2：在下面第二段文字上点右键，看会不会弹出我们的中文菜单；
         同时注意会不会「同时」弹出系统的 Select all 菜单（是否两个都弹）。
"""

import flet as ft


def main(page: ft.Page):
    page.title = "划词/右键 能力探针"
    page.window.width = 720
    page.window.height = 640
    page.scroll = ft.ScrollMode.AUTO

    # 结果显示区（两块测试共用，实时更新）
    result1 = ft.Text("（还没有捕获到选区事件）", size=14, color="#1565C0",
                      selectable=True)
    result2 = ft.Text("（还没有右键菜单事件）", size=14, color="#2E7D32",
                      selectable=True)
    counter = {"sel": 0, "menu": 0}

    # ================= 测试1：SelectionArea.on_change =================
    def on_sel_change(e):
        counter["sel"] += 1
        d = getattr(e, "data", "<无 data 属性>")
        st = getattr(e, "selected_text", "<无 selected_text 属性>")
        # 控制台也打一份
        print(f"[test1] #{counter['sel']} data={d!r} selected_text={st!r}")
        result1.value = (f"触发第 {counter['sel']} 次\n"
                         f"e.data = {d!r}\n"
                         f"e.selected_text = {st!r}")
        result1.update()

    test1_text = ft.SelectionArea(
        on_change=on_sel_change,
        content=ft.Column([
            ft.Text("【测试1 请拖选这一段】这是一段用于测试左键拖选的文字。"
                    "请用鼠标左键在这句话上拖动选中一部分，观察下面蓝色结果区"
                    "是否实时显示你选中的内容。", size=15),
            ft.Text("如果拖选后蓝色结果区一直没变化，说明 on_change 在你机器上"
                    "根本没触发——那浮条方案就得换思路。", size=13,
                    color="#888888"),
        ]),
    )

    # ================= 测试2：ContextMenu 右键自定义菜单 =================
    def on_menu_click(label):
        def _h(e):
            counter["menu"] += 1
            print(f"[test2] #{counter['menu']} 点了：{label}")
            result2.value = f"你点了我们的菜单项：「{label}」（第 {counter['menu']} 次）"
            result2.update()
        return _h

    try:
        test2_ctrl = ft.ContextMenu(
            secondary_trigger=ft.ContextMenuTrigger.DOWN,
            primary_trigger=None,
            tertiary_trigger=None,
            secondary_items=[
                ft.PopupMenuItem(content="🌐 翻译此段", on_click=on_menu_click("翻译此段")),
                ft.PopupMenuItem(content="💡 解释此段", on_click=on_menu_click("解释此段")),
                ft.PopupMenuItem(content="↩ 就此追问", on_click=on_menu_click("就此追问")),
            ],
            content=ft.Container(
                bgcolor="#FFF3E0", padding=16, border_radius=8,
                content=ft.Text(
                    "【测试2 请在这块橙色区域点右键】观察：\n"
                    "① 会不会弹出我们的中文菜单（翻译/解释/追问）？\n"
                    "② 会不会『同时』也弹出系统的 Select all 菜单（两个都弹）？",
                    size=14, selectable=True),
            ),
        )
        test2_note = ft.Text("", size=12, color="#888888")
    except Exception as ex:
        test2_ctrl = ft.Text(f"ContextMenu 构造失败：{ex}", color="#C62828")
        test2_note = ft.Text("", size=12)

    page.add(
        ft.Text("划词 / 右键 能力探针", size=20, weight=ft.FontWeight.BOLD),
        ft.Text(f"flet 版本：{getattr(getattr(ft, 'version', None), 'version', '未知')}",
                size=12, color="#888888"),
        ft.Divider(),
        ft.Text("测试1：左键拖选 → on_change 事件", size=16,
                weight=ft.FontWeight.W_600),
        ft.Container(test1_text, bgcolor="#F5F5F5", padding=12, border_radius=8),
        ft.Container(result1, bgcolor="#E3F2FD", padding=12, border_radius=8),
        ft.Divider(),
        ft.Text("测试2：右键 → 自定义 ContextMenu 菜单", size=16,
                weight=ft.FontWeight.W_600),
        test2_ctrl,
        test2_note,
        ft.Container(result2, bgcolor="#E8F5E9", padding=12, border_radius=8),
    )


if __name__ == "__main__":
    ft.run(main, view=ft.AppView.FLET_APP)
