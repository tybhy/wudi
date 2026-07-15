"""无敌 AI — 工作流执行引擎

负责按照卡片串联关系依次调用 AI，支持条件分支、运行监控和死循环检测。
"""

import json
import threading
import ai_client
import database
import logger


def execute_workflow(wf_id, on_update=None):
    """
    在后台线程中执行整个工作流。

    参数:
        wf_id: 工作流 ID
        on_update: 回调函数，每次状态变化时调用 on_update(info)
    """
    thread = threading.Thread(target=_run_workflow, args=(wf_id, on_update), daemon=True)
    thread.start()
    return thread


def _run_workflow(wf_id, on_update):
    """工作流执行主逻辑（在后台线程中运行）"""

    # 读取工作流数据
    with database.get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT cards_json, connections_json FROM workflows WHERE id=?", (wf_id,))
        row = cursor.fetchone()

    if not row:
        _emit(on_update, {"error": "工作流不存在"})
        return

    cards = json.loads(row[0] or "[]")
    connections = json.loads(row[1] or "[]")

    if not cards:
        _emit(on_update, {"error": "工作流中没有卡片"})
        return

    name_map = {c["id"]: c["name"] for c in cards}
    card_map = {c["id"]: c for c in cards}

    # 找出起始卡片（没有别的卡片输出到它的卡片）
    targets = set()
    for conn in connections:
        t = conn.get("to", "")
        if t:
            targets.add(t)
    start_ids = [c["id"] for c in cards if c["id"] not in targets]

    if not start_ids:
        _emit(on_update, {"error": "未找到起始卡片（可能所有卡片都互相关联了，请检查连线）"})
        return

    # 构建邻接表：from_id → [{to, condition}, ...]
    adj = {}
    for conn in connections:
        from_id = conn.get("from", "")
        to_id = conn.get("to", "")
        condition = conn.get("condition", "")
        if not from_id or not to_id:
            continue
        if from_id not in adj:
            adj[from_id] = []
        adj[from_id].append({"to": to_id, "condition": condition})

    # 初始化状态
    card_outputs = {}   # card_id → 输出文字
    card_status = {}    # card_id → waiting/running/done/failed
    for c in cards:
        card_status[c["id"]] = "waiting"

    step_count = [0]  # 用列表以便在嵌套函数中修改
    MAX_STEPS = 20

    def emit(extra=None):
        steps = []
        for cid, status in card_status.items():
            steps.append({
                "card_id": cid,
                "card_name": name_map.get(cid, "?"),
                "status": status,
                "output": card_outputs.get(cid, ""),
            })
        info = {"steps": steps}
        if extra:
            info.update(extra)
        _emit(on_update, info)

    def run_card(card_id, visited=None):
        if visited is None:
            visited = set()

        # 死循环检测
        if card_id in visited:
            return
        visited.add(card_id)

        step_count[0] += 1
        if step_count[0] > MAX_STEPS:
            card_status[card_id] = "failed"
            card_outputs[card_id] = f"已执行 {MAX_STEPS} 步，超过上限，自动停止"
            emit({"error": f"执行步骤超过上限（{MAX_STEPS} 步），已停止"})
            return

        card = card_map.get(card_id)
        if not card:
            return

        card_status[card_id] = "running"
        emit()

        try:
            # 拼输入：从来源卡片获取输出
            sources = card.get("sources", [])
            input_text = ""
            for src_id in sources:
                if src_id and src_id in card_outputs:
                    input_text += card_outputs[src_id] + "\n"

            system_prompt = card.get("prompt", "") or "你是一个全能的 AI 助手。"
            user_message = input_text.strip() or "请开始执行你的任务。"

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ]

            output = ai_client.call_ai(messages, stream=False)
            card_outputs[card_id] = output
            card_status[card_id] = "done"
            emit()

            # 路由到下一张卡片（条件分支）
            next_conns = adj.get(card_id, [])
            for nc in next_conns:
                to_id = nc.get("to", "")
                condition = nc.get("condition", "")

                if not to_id:
                    continue

                # 检查条件文字是否出现在输出中（空条件=无条件跳转）
                if condition and condition not in output:
                    continue

                # 如果目标卡片还没执行过，继续执行
                if card_status.get(to_id) == "waiting":
                    run_card(to_id, visited.copy())

        except ai_client.AIError as e:
            card_status[card_id] = "failed"
            card_outputs[card_id] = f"AI 调用失败：{e}"
            emit({"error": f"卡片「{card['name']}」执行失败：{e}"})
        except Exception as e:
            card_status[card_id] = "failed"
            card_outputs[card_id] = f"未知错误：{e}"
            emit({"error": f"卡片「{card['name']}」出错：{e}"})

    # 从所有起始卡片开始执行
    for start_id in start_ids:
        if card_status[start_id] == "waiting":
            run_card(start_id)

    emit({"finished": True})


def execute_single_card(wf_id, card_id, on_chunk=None, on_done=None):
    """
    单独执行一张卡片（流式输出）。

    参数:
        wf_id: 工作流 ID
        card_id: 卡片 ID
        on_chunk: 每收到一段文字时回调 on_chunk(text)
        on_done: 执行完成时回调 on_done(full_output) 或 on_done(None, error_msg)
    """
    with database.get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT cards_json, connections_json FROM workflows WHERE id=?", (wf_id,))
        row = cursor.fetchone()

    if not row:
        if on_done:
            on_done(None, "工作流不存在")
        return

    cards = json.loads(row[0] or "[]")
    card = next((c for c in cards if c["id"] == card_id), None)
    if not card:
        if on_done:
            on_done(None, "卡片不存在")
        return

    def _run():
        try:
            # 拼输入
            sources = card.get("sources", [])
            input_text = ""
            for src_id in sources:
                if src_id:
                    # 这里无法获取运行时输出，只用来源卡片的 prompt 作为上下文
                    src_card = next((c for c in cards if c["id"] == src_id), None)
                    if src_card:
                        input_text += f"[来源卡片「{src_card['name']}」的数据将在这里传入]\n"

            system_prompt = card.get("prompt", "") or "你是一个全能的 AI 助手。"
            user_message = input_text.strip() or "请开始执行你的任务。"

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ]

            full = ""
            for chunk in ai_client.call_ai(messages, stream=True):
                full += chunk
                if on_chunk:
                    on_chunk(chunk)

            if on_done:
                on_done(full, None)

        except ai_client.AIError as e:
            if on_done:
                on_done(None, str(e))
        except Exception as e:
            if on_done:
                on_done(None, f"未知错误：{e}")

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


def _emit(callback, info):
    """安全调用回调（回调可能在 UI 线程，需要安全处理）"""
    if callback:
        try:
            callback(info)
        except Exception as e:
            lg = logger.get_logger()
            lg.warning(f"工作流回调异常: {e}")
