"""无敌 AI — AI 调用核心

封装所有跟大模型 API 通信的逻辑：
- 一次性请求 / 流式输出（SSE）
- 上下文拼接（从数据库取消息拼成 OpenAI 格式）
- 错误处理
"""

import json
import requests
import database


class AIError(Exception):
    """AI 调用错误基类"""

    def __init__(self, message, error_type="unknown"):
        super().__init__(message)
        self.error_type = error_type  # network / auth / rate / server / timeout / unknown


def _get_config():
    """从数据库读取 API 配置"""
    return {
        "api_url": database.get_setting("api_url", "https://api.deepseek.com/v1"),
        "api_key": database.get_setting("api_key", ""),
        "model": database.get_setting("model_name", "deepseek-chat"),
        "temperature": float(database.get_setting("temperature", "0.7")),
    }


def _resolve_config(model_config=None):
    """返回最终生效的 API 配置。

    model_config 是一个字典（可含 api_url / api_key / model / temperature 任意项），
    用于多模型对比场景：把同一段上下文用不同的模型配置发送。
    传入的字段优先覆盖 _get_config() 读到的全局配置。
    """
    cfg = _get_config()
    if model_config:
        for k in ("api_url", "api_key", "model", "temperature"):
            if model_config.get(k) is not None:
                cfg[k] = model_config[k]
    return cfg


def call_ai(messages, stream=True, tools=None, api_url=None, api_key=None, model=None,
            temperature=None, model_config=None):
    """
    调用大模型 API。

    参数:
        messages: 标准 OpenAI 格式的消息列表
            [{"role": "system", "content": "..."},
             {"role": "user", "content": "..."},
             {"role": "assistant", "content": "..."}]
        stream: True=流式输出（返回生成器），False=一次性返回完整文本
        tools: 可选，OpenAI Function Calling 格式的工具列表
        api_url / api_key / model / temperature: 单项覆盖（如译球用独立配置）
        model_config: 字典整体覆盖（多模型对比场景），优先级最高，
                      含 api_url / api_key / model / temperature 任意项

    返回:
        stream=True → 生成器，每次 yield 一段新文字
        stream=False → 完整回复字符串（有 tools 时返回完整 choice 字典）

    异常:
        AIError: 网络错误 / API Key 无效 / 超出额度 / 服务器错误
    """
    config = _get_config()
    # 允许调用方覆盖配置（如译球使用独立的 API 地址 / Key / 模型）
    if api_url is not None:
        config["api_url"] = api_url
    if api_key is not None:
        config["api_key"] = api_key
    if model is not None:
        config["model"] = model
    if temperature is not None:
        config["temperature"] = float(temperature)
    # 整体 model_config 覆盖（多模型对比场景）：优先级最高
    if model_config:
        for k in ("api_url", "api_key", "model", "temperature"):
            if model_config.get(k) is not None:
                config[k] = model_config[k]

    if not config["api_key"]:
        raise AIError("请先去设置页配置 API Key（密钥）", "auth")

    url = config["api_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
    }
    body = {
        "model": config["model"],
        "messages": messages,
        "temperature": config["temperature"],
        "stream": stream,
    }

    if tools:
        body["tools"] = tools
        body["stream"] = False  # 工具调用必须非流式
        # 当有 tools 时强制用 call_ai_sync_full 返回完整结构
        try:
            return _call_ai_sync_with_tools(url, headers, body)
        except AIError:
            raise
        except requests.exceptions.Timeout:
            raise AIError("模型响应超时，请重试", "timeout")
        except requests.exceptions.ConnectionError:
            raise AIError("网络连接失败，请检查网络", "network")
        except Exception as e:
            raise AIError(f"请求失败：{str(e)[:80]}", "unknown")

    try:
        if stream:
            return _stream_request(url, headers, body)
        else:
            return _sync_request(url, headers, body)
    except AIError:
        raise
    except requests.exceptions.Timeout:
        raise AIError("模型响应超时，请重试", "timeout")
    except requests.exceptions.ConnectionError:
        raise AIError("网络连接失败，请检查网络", "network")
    except Exception as e:
        raise AIError(f"请求失败：{str(e)[:80]}", "unknown")


def _sync_request(url, headers, body):
    """一次性请求，返回完整文本"""
    resp = requests.post(url, headers=headers, json=body, timeout=60)
    _check_response(resp)
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _stream_request(url, headers, body):
    """流式请求，返回生成器（yield 每一段新文字）

    用 with 上下文管理器包裹，确保请求被提前 break 或异常时连接正确关闭，
    不残留 socket（避免 ResourceWarning / 连接泄漏）。
    """
    with requests.post(url, headers=headers, json=body, timeout=120, stream=True) as resp:
        _check_response(resp)

        # 逐行读取 SSE 数据
        for line in resp.iter_lines(decode_unicode=True):
            if not line:
                continue
            if line.startswith("data: "):
                data_str = line[6:]  # 去掉 "data: " 前缀
                if data_str.strip() == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    delta = data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue


def _check_response(resp):
    """检查 HTTP 响应状态，分类抛出错误"""
    if resp.status_code == 200:
        return

    try:
        error_msg = resp.json().get("error", {}).get("message", resp.text)
    except Exception:
        error_msg = resp.text

    if resp.status_code in (401, 403):
        raise AIError(f"API Key（密钥）无效：{error_msg[:80]}", "auth")
    elif resp.status_code == 429:
        raise AIError("API 调用次数已用完或频率过高，请稍后再试", "rate")
    elif resp.status_code >= 500:
        raise AIError(f"模型服务器错误：{error_msg[:80]}", "server")
    else:
        raise AIError(f"请求失败 [{resp.status_code}]：{error_msg[:80]}", "unknown")


def _call_ai_sync_with_tools(url, headers, body):
    """带 tools 参数的同步请求，返回完整 choice 字典（包含 tool_calls）"""
    resp = requests.post(url, headers=headers, json=body, timeout=120)
    _check_response(resp)
    data = resp.json()
    choice = data["choices"][0]
    msg = choice.get("message", {})
    return {
        "content": msg.get("content"),
        "tool_calls": msg.get("tool_calls"),
        "role": "assistant",
    }


def call_ai_tool_loop(messages, tools, max_iterations=5, model_config=None):
    """
    带工具调用的 AI 对话循环。

    反复调用 AI，当 AI 返回 tool_calls 时执行对应 Skill，
    结果追加到 messages 中继续对话，直到 AI 返回纯文本或达到最大轮次。

    参数:
        messages: 消息列表（会被原地修改：追加 tool_call 结果和 assistant 回复）
        tools: OpenAI Function Calling 格式工具列表（为空则直接调用 call_ai）
        max_iterations: 最大循环次数（防止死循环）

    返回:
        最终回复文本
    """
    from skill_registry import get_registry

    if not tools:
        return call_ai(messages, stream=False, model_config=model_config)

    registry = get_registry()

    for _ in range(max_iterations):
        resp = call_ai(messages, tools=tools, model_config=model_config)

        text_content = resp.get("content", "")
        tool_calls = resp.get("tool_calls")

        # 没有 tool_calls → 纯文本回复，结束
        if not tool_calls or len(tool_calls) == 0:
            return text_content or ""

        # 把 AI 的 tool_calls 消息加入对话记录
        assistant_msg = {
            "role": "assistant",
            "content": text_content,
            "tool_calls": tool_calls,
        }
        messages.append(assistant_msg)

        # 依次执行每个 tool_call
        for tc in tool_calls:
            func_info = tc.get("function", {})
            func_name = func_info.get("name", "")
            try:
                args = json.loads(func_info.get("arguments", "{}"))
            except json.JSONDecodeError:
                raw_args = func_info.get("arguments", "")
                import logger
                lg = logger.get_logger()
                lg.warning(f"AI 返回的 tool_call arguments JSON 格式错误: {raw_args[:200]}")
                args = {}

            result = registry.execute(func_name, **args)

            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", ""),
                "content": result,
            })

    # 达到最大轮次：最后一次强制不带 tools 调用，取纯文本回复
    try:
        resp = call_ai(messages, stream=False, model_config=model_config)
        if isinstance(resp, dict):
            return resp.get("content", "") or ""
        return str(resp) if resp else ""
    except Exception:
        return "（已达到最大工具调用轮次，但未能生成最终回复，请稍后重试）"


def call_ai_tool_loop_stream(messages, tools, on_text=None, stop_check=None,
                             on_tool_call=None, max_iterations=5, model_config=None):
    """流式版本的带工具对话循环：文本逐字输出 + 支持中途停止。

    与 call_ai_tool_loop 的区别：本函数在后台线程里逐段 yield 文本（通过 on_text
    回调传出，由调用方负责刷新 UI），并在每次分片 / 每轮之间检查 stop_check()，
    一旦返回 True 就尽快停止；有工具调用时通过 on_tool_call(name) 回调通知调用方
    显示「正在调用工具…」状态。返回最终完整回复文本。

    参数:
        messages: 消息列表（会被原地修改：追加 tool_calls 结果与 assistant 回复）
        tools: OpenAI Function Calling 格式工具列表（为空则退化为普通流式）
        on_text: 回调，每收到一段文本分片调用 on_text(chunk)（后台线程调用）
        stop_check: 回调，返回 True 时尽快停止（返回已收集到的文本）
        on_tool_call: 回调，开始执行某个工具时调用 on_tool_call(name)（可选）
        max_iterations: 最大工具循环次数
    """
    from skill_registry import get_registry

    config = _resolve_config(model_config)
    if not config["api_key"]:
        raise AIError("请先去设置页配置 API Key（密钥）", "auth")

    url = config["api_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
    }

    def _should_stop():
        return bool(stop_check and stop_check())

    if not tools:
        # 退化：纯文本流式
        full = ""
        for chunk in call_ai(messages, stream=True, model_config=model_config):
            if _should_stop():
                break
            full += chunk
            if on_text:
                on_text(chunk)
        return full

    registry = get_registry()
    full = ""

    for _ in range(max_iterations):
        if _should_stop():
            break
        body = {
            "model": config["model"],
            "messages": messages,
            "temperature": config["temperature"],
            "stream": True,
            "tools": tools,
        }
        try:
            # with 上下文管理器：请求被 break / 异常 / 停止时连接正确关闭，不残留 socket
            with requests.post(url, headers=headers, json=body, timeout=120, stream=True) as resp:
                _check_response(resp)

                # 解析 SSE：累加文本分片 + 组装流式 tool_calls（按 index 拼接）
                turn_text = ""
                tool_calls = {}  # index -> {id, name, args}
                try:
                    for line in resp.iter_lines(decode_unicode=True):
                        if _should_stop():
                            break
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str.strip() == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        choices = data.get("choices", [{}])
                        if not choices:
                            continue
                        delta = choices[0].get("delta", {})
                        content = delta.get("content", "")
                        if content:
                            full += content
                            turn_text += content
                            if on_text:
                                on_text(content)
                        for tc in delta.get("tool_calls", []) or []:
                            idx = tc.get("index", 0)
                            if idx not in tool_calls:
                                tool_calls[idx] = {"id": "", "name": "", "args": ""}
                            func = tc.get("function", {}) or {}
                            if tc.get("id"):
                                tool_calls[idx]["id"] = tc["id"]
                            if func.get("name"):
                                tool_calls[idx]["name"] += func["name"]
                            if func.get("arguments"):
                                tool_calls[idx]["args"] += func["arguments"]
                except AIError:
                    raise
                except Exception as e:
                    raise AIError(f"流式解析失败：{str(e)[:80]}", "unknown")
                # 本轮没有 tool_calls → 纯文本回复，结束外层循环
                if not tool_calls:
                    break
        except AIError:
            raise
        except requests.exceptions.Timeout:
            raise AIError("模型响应超时，请重试", "timeout")
        except requests.exceptions.ConnectionError:
            raise AIError("网络连接失败，请检查网络", "network")
        except Exception as e:
            raise AIError(f"请求失败：{str(e)[:80]}", "unknown")

        # 通知调用方正在执行工具（用于状态提示）
        if on_tool_call:
            for t in tool_calls.values():
                try:
                    on_tool_call(t["name"])
                except Exception:
                    pass

        # 把 AI 的 tool_calls 消息加入对话记录，并依次执行
        assistant_msg = {
            "role": "assistant",
            "content": turn_text,
            "tool_calls": [
                {
                    "id": t["id"],
                    "type": "function",
                    "function": {"name": t["name"], "arguments": t["args"]},
                }
                for t in tool_calls.values()
            ],
        }
        messages.append(assistant_msg)
        for t in tool_calls.values():
            try:
                args = json.loads(t["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            try:
                result = registry.execute(t["name"], **args)
            except Exception as e:
                result = f"工具执行出错：{str(e)[:120]}"
            messages.append({
                "role": "tool",
                "tool_call_id": t["id"],
                "content": result,
            })
        # 继续下一轮（会流式输出下一轮文本）

    return full


def _truncate_to_budget(messages):
    """按 token 预算从最旧消息开始丢弃，直到不超过上限（始终保留 index 0 的 system 提示词）。

    预算 = context_window * 0.85（留 15% 余量给输出），最小 1000 token。
    只丢弃 index>=1 的历史消息，绝不删除 system。
    统一给 build_context 与 chat_component._do_ai_call 复用，避免两份截断逻辑漂移。
    """
    try:
        context_window = int(database.get_setting("context_window", "64000"))
    except (ValueError, TypeError):
        context_window = 64000
    max_tokens = int(context_window * 0.85)
    if max_tokens < 1000:
        max_tokens = 1000
    # 一次性算总量，之后每次只减「被弹出的一条」的估算（O(n) 而非 O(n²)）
    estimated = _estimate_tokens(messages)
    while len(messages) > 1 and estimated > max_tokens:
        removed = messages.pop(1)
        estimated -= _estimate_tokens([removed])
    return messages


def build_context(conversation_id, system_prompt, user_message=None, assistant_memories=None):
    """
    从数据库取历史消息，拼接成完整的 OpenAI 格式上下文。

    参数:
        conversation_id: 对话卡片 ID
        system_prompt: 系统提示词（人设）
        user_message: 用户刚发的新消息
        assistant_memories: 助手的记忆摘要列表（可选），每项是字符串

    返回:
        标准 OpenAI 格式的消息列表
    """
    context_length = int(database.get_setting("context_length", "20"))

    # 从数据库取最近的 N 条消息（N * 2，因为每轮有 user + assistant 两条）
    with database.get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
            (conversation_id, context_length * 2),
        )
        rows = cursor.fetchall()

    # 反转回时间正序
    rows = list(reversed(rows))

    # 拼接系统提示词（含助手记忆）
    full_system = system_prompt or "你是一个全能的 AI 助手。"
    if assistant_memories:
        memory_text = "\n".join(f"- {m}" for m in assistant_memories if m)
        if memory_text:
            full_system += f"\n\n【关于这个用户，你已知的信息】：\n{memory_text}"

    messages = [{"role": "system", "content": full_system}]

    # 加入历史消息
    for row in rows:
        messages.append({"role": row[0], "content": row[1]})

    # 加入新用户消息（调用方若已把用户消息写入历史，可不传 user_message 避免重复）
    if user_message:
        messages.append({"role": "user", "content": user_message})

    # 按 token 预算截断历史（保留 system，丢弃最旧消息）
    return _truncate_to_budget(messages)


def _is_cjk(ch):
    """判断字符是否属于中日韩统一表意文字（含日文假名、韩文音节）"""
    o = ord(ch)
    return (
        0x4E00 <= o <= 0x9FFF      # 中日韩统一表意文字
        or 0x3400 <= o <= 0x4DBF   # 扩展 A
        or 0x3040 <= o <= 0x30FF   # 日文平假名 / 片假名
        or 0xAC00 <= o <= 0xD7AF   # 韩文音节
    )


def _estimate_tokens(messages):
    """粗略估算 token 数。

    中文 / 日文 / 韩文等 CJK 字符按约 1.5 token，其它字符（英文、数字、标点）
    按约 0.3 token。每条消息的 role / 结构开销另计约 4 token。
    这是一个保守的近似，仅用于判断是否需要截断历史上下文。
    """
    total = 0
    for msg in messages:
        content = msg.get("content", "") or ""
        for ch in content:
            total += 1.5 if _is_cjk(ch) else 0.3
    total += len(messages) * 4
    return int(total)


# ================================================================
# 测试用：无 API 也可走通的本地模拟（开发调试用）
# ================================================================

def call_ai_mock(messages, stream=True):
    """
    模拟 AI 调用（不联网，用于测试 UI）。
    收到什么就回复什么，带简单的延迟。
    """
    user_msg = messages[-1]["content"] if messages else ""

    response = f"【模拟回复】你说：{user_msg[:50]}..."

    if stream:
        import time

        def _mock_gen():
            for char in response:
                yield char
                time.sleep(0.03)  # 模拟打字延迟

        return _mock_gen()
    else:
        return response
