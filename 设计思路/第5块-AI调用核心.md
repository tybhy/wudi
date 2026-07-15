# 第5块：AI 调用核心 — 设计思路

## 要做什么

一个 ai_client.py 模块，封装所有跟大模型 API 通信的逻辑。
主要功能：
1. 发送对话请求（一次性返回）
2. 流式输出（SSE 逐字返回）
3. 上下文拼接（从数据库取消息拼成 OpenAI 格式）
4. 错误处理（超时、Key无效、额度用完等）

## 函数设计

### call_ai(messages, stream=True) -> generator
- 参数 messages：标准 OpenAI 格式的消息列表
- stream=True 时返回生成器（yield 每一段新文字）
- stream=False 时返回完整文本
- 内部处理：读取设置中的 api_url、api_key、model_name、temperature

### call_ai_with_context(conversation_id, system_prompt, user_message, stream=True) -> generator
- 从数据库取最近 N 条消息
- 拼上 system_prompt
- 拼上用户新消息
- 调用 call_ai
- 返回生成器

### 流式输出原理
- 请求时设置 "stream": True
- API 返回 SSE（Server-Sent Events）格式
- 逐行读取：每一行是 "data: {...JSON...}"
- 解析 JSON 取 delta.content 字段
- yield 出去

### 上下文截断
- 取最近 N 条（N 来自设置 context_length）
- 估算 token 数（粗略算法：中文 1 字 ≈ 1.5 token，英文 1 词 ≈ 1.3 token）
- 如果超出模型限制（默认 128K），自动丢弃最旧消息

### 错误分类
- 网络错误 → raise ConnectionError
- 401/403 → API Key 无效
- 429 → 超出频率限制
- 5xx → 服务器错误
- 超时 → TimeoutError

## 依赖
- requests 库（HTTP 请求）
- database 模块（读设置）
