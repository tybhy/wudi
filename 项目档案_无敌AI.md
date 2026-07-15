# 无敌 AI 桌面精灵 — 项目完整档案

> 最后更新：2026-07-13（补充 ChatComponent 组件化重构后的真实状态）
> 此文件是项目全貌的完整记录，换 API Key（应用程序接口密钥）或换电脑后可凭此文件无缝恢复开发。

---

## 一、项目概览

| 项目 | 说明 |
|------|------|
| 名称 | 无敌（Wudi） |
| 类型 | AI 桌面精灵，类 WorkBuddy 的 AI 助手 |
| 作者 | 太阳薄荷雨 |
| 技术栈 | Python（编程语言）3.10 + Flet（Python桌面应用框架）0.85.3 + SQLite（轻量数据库） |
| 运行方式 | WEB_BROWSER 模式（本地启动网页服务，浏览器打开 http://localhost:8550） |
| 打包方式 | PyInstaller（Python打包工具）onefile（单文件exe），console=False（隐藏黑窗口） |
| 当前版本 | v1.0.0（已完成 ChatComponent 组件化重构；功能可用，遗留若干真实 bug 待修，见 §六之二） |
| 编程难度 | 实习生级别 —— 用户只学到 for 循环，英语一窍不通，全程由 AI 辅助开发 |

---

## 二、用户需求演变历史（按时间顺序）

### 阶段 1：原始想法（2026-07-07 最早对话）

1. **"做一个前端，直接接上大模型，固定一个人设，打包成 exe"** —— 最初的核心需求：桌面 AI 软件
2. **"搞好看的 UI，换背景图片"** —— 重视外观
3. **"功能做成卡片形式"** —— 所有功能以卡片呈现，用户可勾选，可自定义卡片大小和位置（类似华为手机大文件夹）
4. **"可以搞自动化定时任务"** —— 比如每天 9 点自动搜 AI 热点
5. **"工作流串联"** —— 多张卡片串联：A 卡片的输出传给 B 卡片，B 卡片每隔一段时间拉取 A 的输出，最终实现一条流水线
6. **"实时翻译悬浮窗"** —— 点击悬浮窗翻译当前页面（暂缓，初版不做）
7. **"查阅/修改 Word、Excel、PDF 等功能"** —— 引入 Skill 系统概念
8. **"UI 抄袭 WorkBuddy"** —— 配色青绿色+白色大量留白，侧边栏导航

### 阶段 2：功能细化（第一轮梳理）

9. **首页**：进入软件默认显示"无敌"两个大字即可
10. **侧边栏导航项**：首页、新建对话、助手、工作区、历史对话、设置、关于
11. **"助手"页面**：类似豆包 —— 一个长期对话窗口，尽量保留记忆
12. **"工作区"页面**：点进去显示各种工作卡片，可以新建工作。例如新建"改代码"，点进去有个编排面板，可串联多张 AI 卡片
13. **历史对话页**：整行格子（grid，网格）排列，用户可拖拽调位置和尺寸（吸附整格，如 1,2,3 格宽），圆角卡片
14. **网格系统**：每行 N 格固定（比如 8 列），用户只能选 1、2、3 这种整数格，不能选 1.3 这种小数格
15. **配色**：WorkBuddy 青绿色+白色，大量留白

### 阶段 3：技术决策

16. **数据库**：最初想用 MongoDB（用户实习用过），后改为 SQLite（本地单文件数据库，放 data/ 目录下，exe 发给舍友拖到电脑上就能直接用，无需安装）
17. **不需要两台电脑共享数据** —— 全部存在本地
18. **程序名为"无敌"**，路径 D:\4.9\xuexi\A\wudi
19. **Skill 系统**：用户自己找 .py 文件上传到 skills/ 目录，自动生效
20. **搜索 API**：优先用聚合搜索，用户不需要自己注册各种 Key
21. **头像/资源管理**：统一汇总到 resources/ 大文件夹，分 app/、agents/、cards/、backgrounds/、presets/ 五个子目录，用户直接进文件夹替换图片即可

### 阶段 4：交互细节

22. **对话搜索+节点面板**：像 DeepSeek 网页端右侧的节点面板，每次对话一个节点，点击快速跳转
23. **重新编辑**：从某个消息重新编辑，该消息之后的所有记录全部清除
24. **删除功能**：像微信/QQ 那样 —— 长按进入选择模式，可以多选后批量删除
25. **Enter 键发送**，Shift+Enter 换行
26. **快捷键暂不做**（怕和系统快捷键打架）
27. **暗色模式暂不做**

### 阶段 5：打包需求

28. **打包成单个 exe**（PyInstaller onefile），发给舍友直接能用
29. **console=False** —— 没有黑窗口，纯桌面应用
30. **允许用户替换资源**：在 exe 旁边建 resources/ 目录就能覆盖内置资源

---

## 三、项目文件结构

```
D:\4.9\xuexi\A\wudi\          ← 项目根目录
├── main.py                    ← 主入口（Flet 启动、页面路由、侧边栏组装）
├── ai_client.py               ← AI 调用核心（call_ai、build_context、AIError）
├── database.py                ← 数据库初始化和基础操作（SQLite）
├── theme.py                   ← 颜色和样式常量
├── logger.py                  ← 日志系统（保留最近7天）
├── resource_loader.py         ← 资源加载（图片、预设模板、头像列表）
├── sidebar.py                 ← 侧边栏组件（自定义，支持折叠/展开）
├── workflow_engine.py         ← 工作流执行引擎（卡片串联、条件分支、死循环检测）
├── build.spec                 ← PyInstaller 打包配置文件
│
├── views/                     ← 页面视图包
│   ├── __init__.py            ← 空包文件
│   ├── home.py                ← 首页（"无敌"大字 + Logo + 背景图）
│   ├── chat_component.py      ← 聊天组件核心（约 844 行）：消息气泡、流式输出、节点面板、右键菜单、选择/批量删除、重新编辑、记忆生成。聊天窗口与助手页面共用
│   ├── chat.py                ← 新建对话页面 + 聊天窗口视图（薄包装，委托给 ChatComponent）
│   ├── assistant.py           ← 助手页面（薄包装，复用 ChatComponent，开启 enable_memory）
│   ├── workspace.py           ← 工作区页面（工作列表、编排面板、卡片串联、运行监控）
│   ├── history.py             ← 历史对话页面（流式布局版：删除/重命名/尺寸调整/自动排列/搜索已实现；拖拽因 Flet 0.85.3 限制未做）
│   ├── settings.py            ← 设置页面（模型/外观/智能体/Skill/数据/系统）
│   └── about.py               ← 关于页面（版本、作者信息）
│
├── skills/                    ← Skill 插件目录（用户可自制 .py 文件放进来）
│   ├── read_docx.py           ← 读取 Word 文档
│   ├── read_xlsx.py           ← 读取 Excel 表格
│   ├── read_pdf.py            ← 读取 PDF 文件
│   ├── write_docx.py          ← 输出/修改 Word 文档
│   ├── write_xlsx.py          ← 输出/修改 Excel 表格
│   ├── img2pdf.py             ← 图片转 PDF
│   ├── web_search.py          ← 网页搜索
│   ├── get_time.py            ← 获取当前时间
│   └── clipboard.py           ← 剪贴板读写
│
├── resources/                 ← 资源大文件夹（用户可通过替换文件自定义）
│   ├── README.txt             ← 使用说明
│   ├── app/                   ← 软件头像（app_icon.png, tray_icon.png, app_logo.png）
│   ├── agents/                ← 智能体头像（assistant.png, default.png 等）
│   ├── cards/                 ← 卡片背景图
│   ├── backgrounds/           ← 页面背景图（home_bg.png, chat_bg.png）
│   └── presets/               ← 人设预设模板（JSON 配置文件）
│       ├── general.json       ← 通用助手
│       ├── catgirl.json       ← 傲娇猫娘
│       ├── teacher.json       ← 编程老师
│       └── writer.json        ← 写作助手
│
├── data/                      ← 运行时数据目录（程序自动创建）
│   ├── wudi.db                ← SQLite 数据库文件
│   ├── wudi_backup.db         ← 自动备份
│   └── logs/                  ← 日志文件（按日期，保留7天）
│
└── dist/                      ← 打包输出目录
    └── 无敌.exe               ← 打包好的单个可执行文件
```

---

## 四、各文件详细说明

### 4.1 main.py — 主入口

- **uxorn 防崩溃修复**（第 7-16 行）：PyInstaller console=False 打包后 sys.stdout/stdin 为 None（空值），uxorn 初始化日志时会崩溃。在 import flet 之前重定向到 os.devnull（空设备）。
- **路径处理**（第 21-28 行）：区分开发模式 vs PyInstaller 打包模式（sys.frozen=True），微信 MEIPASS（临时解压目录）存放只读资源，exe 同目录优先读取用户覆盖文件。
- **get_resource_path()**（第 33-48 行）：查找顺序为微信_MEIPASS → exe 所在目录。
- **main() 主函数**（第 66-186 行）：
  - 窗口 1200×800，最小 900×600，浅色主题
  - 初始化数据库 → 初始化资源目录 → 初始化日志
  - 右侧主内容区 content_area
  - switch_page(page_key) 路由逻辑（第 112-166 行）：
    - "new_chat" → 弹创建对话窗口
    - "history" → build_history_view(page, on_open_chat=open_chat)
    - "settings" → build_settings_view(page)
    - "home" → build_home_view()（不传 page）
    - "assistant" → build_assistant_view(page)
    - "workspace" → build_workspace_view(page)
    - "about" → build_about_view()（不传 page）
  - 侧边栏 + 内容区 = Row（行式布局）布局，初始加载首页
- **启动**（第 190-191 行）：`ft.run(main, view=ft.AppView.WEB_BROWSER, port=8550)`

### 4.2 ai_client.py — AI 调用核心

- **AIError 异常类**（第 14-19 行）：分类为 network/auth/rate/server/timeout/unknown
- **_get_config()**（第 22-29 行）：从数据库读取 api_url（接口地址）、api_key（密钥）、model（模型名称）、temperature（温度，控制随机性）
- **call_ai(messages, stream=True)**（第 32-79 行）：统一的 AI 调用入口
  - stream=True → 返回生成器（流式输出，逐字显示）
  - stream=False → 返回完整文本
  - 异常分类处理（超时、网络断连、通用错误）
- **_stream_request()**（第 90-110 行）：SSE 流式数据处理（SSE = 服务器推送事件，一种逐条接收数据的技术）
- **_sync_request()**（第 82-87 行）：一次性请求
- **_check_response()**（第 113-130 行）：HTTP（网络协议）状态码分类处理
  - **build_context()**（第 133-195 行）：从数据库拼接 OpenAI 格式上下文
    - 支持上下文长度配置（context_length 设置项）
    - 支持助手记忆注入（assistant_memories 参数）
    - 简单 token 估算（token = AI 计费字数单位，中文约 1 字=1.5 token），超过 100K 自动丢弃最旧消息
    - **注意：此函数仍未被调用** —— 实际拼接逻辑在 `views/chat_component.py` 的 `_do_ai_call()` 中（含工具描述注入、token 滚动窗口、记忆注入）。可保留参考或后续统一复用。
- **call_ai_mock()**（第 203-222 行）：无 API 的本地模拟函数（开发调试用）

### 4.3 database.py — 数据库

- 数据库位置：`data/wudi.db`
- **init_db()**（第 22-123 行）：
  - 启动时完整性检查（PRAGMA integrity_check），失败则从备份恢复，再不行则重建
  - WAL 模式（Write-Ahead Logging = 先写日志再写数据库，提高并发性能）
  - 启用外键约束
  - 5 张表：
    1. **conversations**（对话卡片表）：每行一个对话，存储名称、头像、人设
    2. **messages**（消息表）：每条消息关联一个对话卡片（外键级联删除）
    3. **assistant_memory**（助手记忆摘要表）：存储每次对话后自动生成的用户记忆
    4. **workflows**（工作流表）：存储卡片串联配置（JSON 格式）
    5. **settings**（全局设置表）：Key-Value 结构的设置项
  - 默认设置项：api_url、api_key、model_name、temperature、context_length、theme_color、close_behavior、auto_start、assistant_prompt、assistant_avatar
- **get_setting() / set_setting()**：读写设置
- **now_str()**：ISO 格式当前时间
- **new_id()**：12 位 UUID（全局唯一标识符，保证 ID 不重复）
- **export_data() / import_data()**：数据备份/恢复（ZIP 格式）

### 4.4 theme.py — 样式常量

- 主色：#00BFA5（青绿色）、深色：#00897B
- 背景：白色 #FFFFFF、侧边栏 #FAFAFA、选中态 #E0F2F1
- 文字：主文字 #212121、次要文字 #757575
- 分隔线：#EEEEEE
- 圆角：卡片 12px、按钮 8px
- 侧边栏：展开 240px、折叠 56px
- 栅格：8 列、间距 12px

### 4.5 sidebar.py — 侧边栏

- **自定义侧边栏**（不依赖 Flet NavigationRail，因为 0.85 版本兼容问题）
- **SidebarItem 类**：icon（图标emoji）+ label（标签文字）+ page_key（页面键名）
- **NAV_ITEMS**（主菜单）：首页、新建对话、助手、工作区、历史对话、设置
- **BOTTOM_ITEMS**（底部菜单）：关于
- **Sidebar 类**：
  - selected_key 属性切换选中态
  - _expanded 控制折叠/展开
  - _build_nav_item() 根据折叠态构建不同样式
  - 折叠按钮 "◀"/"▶" 切换
- **注意**："新建对话"点击不设置 selected_key（因为它是弹窗不是页面）

### 4.6 workflow_engine.py — 工作流执行引擎

- **execute_workflow(wf_id, on_update)**（第 13-23 行）：在后台线程中执行整个工作流
- **_run_workflow()**（第 26-172 行）：
  - 从数据库读取 cards_json（卡片列表）和 connections_json（连线关系）
  - 找出起始卡片（没有卡片输出到它的）
  - 构建邻接表（有向图，表示卡片之间的数据流向）
  - MAX_STEPS = 20（防死循环）
  - run_card() 递归执行：拼输入 → 调 AI → 保存输出 → 根据条件路由到下一张
- **execute_single_card()**（第 175-241 行）：单独执行一张卡片（支持流式输出）
- **已知限制 / 当前状态**：
  - 条件路由：condition 文字需出现在 AI 输出中才跳转
  - **无条件路由已修复**：卡片编辑保存时只要求 `to` 非空即可保存连接（`workspace.py` 的 save_card_edit：`if oc.get("to"): connections_data.append(oc)`），空 condition 即无条件跳转，不再被丢弃
  - **线程安全（✅ 已修复，见 N2）**：`execute_workflow` 在后台线程执行，监控回调 `on_monitor_update` 与单卡 `on_done` 已统一改为通过 `page.run_task()` 切回主线程更新 UI（且补上了原缺失的 `_monitor_lock` 定义）。聊天组件 ChatComponent 与工作区现已一致

### 4.7 resource_loader.py — 资源加载

- 查找策略：exe 同目录优先（用户可覆盖）→ 打包内置目录（默认）
- **ensure_resources()**：创建 resources/ 目录结构和 README.txt
- **load_image()**：加载图片，不存在返回 None（调用方用占位符）
- **list_agents()**：列出 agents/ 下所有图片（按扩展名筛选）
- **list_presets()**：列出所有 JSON 人设预设
- **4 个默认预设**：通用助手（友好耐心）、傲娇猫娘（喵~）、编程老师（教 Python）、写作助手（润色改写）

### 4.8 logger.py — 日志系统

- 按日期分文件，保留 7 天
- 只记录 WARNING（警告级别）及以上的日志
- encoding="utf-8" 支持中文

### 4.9 视图文件

#### views/home.py — 首页
- 显示 Logo（如果有）+ "无  敌" 大字 + 副标题"你的 AI 助手"
- 支持背景图，没有背景图就用纯白色
- **不接收 page 参数**（不涉及交互）

#### views/chat_component.py — 聊天组件核心（约 844 行，最关键文件）
- **ChatComponent 类**：聊天窗口与助手页面共用的统一组件（2026-07 组件化重构后，chat.py / assistant.py 仅剩薄包装）
- 功能：
  1. 消息气泡（用户靠右、AI 靠左），Markdown 渲染
  2. 流式输出：后台线程跑 AI（`_do_ai_call`），主线程用 `page.run_task()` 渲染回复（**线程安全**）
  3. 复制按钮、思考中动画
  4. 节点面板（右侧）：用户消息作为可点击节点，点击滚动定位；搜索时同步筛选
  5. 对话内搜索
  6. 选择模式 + 批量删除
  7. 重新编辑：右键/长按 → `show_context_menu` → "重新编辑"（`on_long_press` 已绑定，功能可用）
  8. Enter 发送（键盘事件 `_on_page_key`）、发送后焦点回到输入框
  9. 更新 conversations.updated_at
  10. 工具调用：有 Skill 时走 `call_ai_tool_loop`，否则普通流式
- **当前已知问题**：
  - （历史）`_update_streaming_ui()` / `_display_final_reply()` 死代码 → ✅ 已于 2026-07-13 删除（N6）
  - （历史）`_generate_memory()` 未被调用 → ✅ 已于 2026-07-13 接线，且改为「仅对话消息数 > 10 条时生成摘要」，避免短对话频繁消耗 API（N3）
  - （历史）`call_ai_tool_loop` 循环耗尽返回 None → ✅ 已于 2026-07-13 修复为返回纯文本/兜底提示（N4）

#### views/chat.py — 新建对话 + 聊天窗口（约 198 行，薄包装）
- `build_new_chat_view(page, on_created)`：直接渲染在内容区的「新建对话」页面
- `build_chat_view(page, conversation_id)`：仅 `comp = ChatComponent(...); return comp.build()`，所有逻辑在组件内

#### views/assistant.py — 助手页面（约 42 行，薄包装）
- `build_assistant_view(page)`：确保 `__assistant__` 对话记录存在 → `ChatComponent(..., enable_memory=True)` → `comp.build()`
- 因复用 ChatComponent，第三轮文档里「assistant 缺 Enter / 无节点面板 / handle_click 未绑定 / 不更新 updated_at」等均已解决
- 唯一遗留：记忆生成 `_generate_memory` 未接线（见 N3）

#### views/workspace.py — 工作区页面（约 606 行）
- 两层结构：工作列表页 → 编排面板
- 工作列表页：卡片网格展示所有工作 + "新建工作"按钮
- 编排面板：
  - 串联概览图（显示卡片之间的数据流向）
  - 卡片网格（编辑/运行/删除按钮）
  - 卡片编辑弹窗（名称、提示词、输入来源、条件分支输出规则）
  - 运行监控面板（每张卡片的执行状态）
  - 运行全部 + 删除工作
- **已知问题**：
  - 无条件路由：**已修复**（保存时只要求 `to` 非空，见 §4.6）
  - 监控面板回调在后台线程中修改 UI 控件（线程不安全，见 N2）

#### views/history.py — 历史对话（流式布局版已实现）
- 固定宽度「流式换行」布局：`ft.Row(wrap=True)` 从左到右排卡片，超出窗口宽度的卡片自动顺延下一行；仅上下滚动（无横向滚动、无拖拽）
- 卡片尺寸/顺序读 `conversations.card_width/card_height/card_row/card_col`（card_row/card_col 作为流式显示顺序键）
- **拖拽移动**：Flet 0.85.3 的 `GestureDetector` 跟手拖拽实测不可用，已移除；改用「⤢ 改尺寸 + 📐 自动排列」组织布局（点击卡片上半部分进对话）
- **尺寸调节**：卡片 ⤢ 按钮弹「调整卡片尺寸」输入框（列数 1-8 × 行数 ≥1）；新建对话默认 1×1
- **✏️ 重命名**：弹窗输入新名写库
- **🗑️ 删除**：确认弹窗（自定义 overlay 模态）→ 删 conversations 记录，外键级联删 messages（依赖 N1 的 `PRAGMA foreign_keys=ON`）
- **📐 自动排列**：标题栏按钮触发 `database.auto_arrange`（行优先贪心装箱）把所有卡片按当前尺寸紧凑重排，填补改小卡片后留下的空隙
- **顶部搜索框**：按名称实时筛选（LIKE）
- **老数据整理**：首次进入调 `database.ensure_no_overlap` 把早期都挤在 (0,0) 的卡片铺开；新建对话用 `database.find_empty_grid_slot` 分配空位
- 所有弹窗/确认框均用自定义 overlay 模态（规避 Flet 0.85.3 AlertDialog/page.dialog 问题）

#### views/settings.py — 设置页面（约 460 行）
- 6 大设置模块：
  1. **模型设置**：模型选择下拉框、API 地址/Key、温度滑块、上下文长度、测试连接按钮
  2. **外观设置**：首页/聊天背景图选择
  3. **智能体管理**：助手头像选择、人设提示词、记忆摘要管理（查看/删除）
  4. **Skill 管理**：已安装 Skill 列表 + 每个 Skill 的启用/禁用开关（开关状态存入 `settings.disabled_skills`，调用 `get_tools(disabled=...)` 时生效，关闭后该 Skill 不再被 AI 调用）、导入新 Skill
  5. **数据管理**：导出/导入数据（ZIP）、清空所有数据
  6. **系统设置**：开机自启开关、关闭行为（最小化到托盘/直接退出）

#### views/about.py — 关于页面
- 显示"无敌 AI 桌面精灵"、版本号 v1.0.0、作者 "太阳薄荷雨"
- 纯展示页面，无交互

---

## 五、数据库表结构

### conversations（对话卡片表）
| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | 对话唯一ID |
| name | TEXT | 对话名称 |
| agent_avatar | TEXT | 智能体头像文件名 |
| system_prompt | TEXT | 系统提示词（人设） |
| card_col | INTEGER | 卡片列位置（栅格用） |
| card_row | INTEGER | 卡片行位置 |
| card_width | INTEGER | 卡片宽度（格数） |
| card_height | INTEGER | 卡片高度（格数） |
| created_at | TEXT | 创建时间 |
| updated_at | TEXT | 最后更新时间 |

### messages（消息表）
| 字段 | 类型 | 说明 |
|------|------|------|
| id | INTEGER PK | 自增消息ID |
| conversation_id | TEXT FK | 所属对话卡片ID（外键，级联删除） |
| role | TEXT | 角色（user/system/assistant） |
| content | TEXT | 消息内容 |
| token_count | INTEGER | token 数（预留） |
| created_at | TEXT | 创建时间 |

### assistant_memory（助手记忆表）
| 字段 | 类型 | 说明 |
|------|------|------|
| id | INTEGER PK | 自增ID |
| summary | TEXT | 记忆摘要文本 |
| created_at | TEXT | 创建时间 |

### workflows（工作流表）
| 字段 | 类型 | 说明 |
|------|------|------|
| id | TEXT PK | 工作流ID |
| name | TEXT | 工作名称 |
| cards_json | TEXT | 卡片列表（JSON） |
| connections_json | TEXT | 连线关系（JSON） |
| created_at | TEXT | 创建时间 |
| updated_at | TEXT | 更新时间 |

### settings（设置表）
| 字段 | 类型 | 说明 |
|------|------|------|
| key | TEXT PK | 设置项名称 |
| value | TEXT | 设置项值 |

---

## 六、三轮代码审查发现的全部 Bug

### 第一轮审查（10 个 bug，已全部修复）

| # | 严重度 | 文件 | 问题 | 修复状态 |
|---|--------|------|------|----------|
| 1 | 严重 | main.py:146,153 | build_assistant_view 和 build_workspace_view 缺少 page 参数 | ✅ 已修复 |
| 2 | 严重 | chat.py | reload_chat_view 函数未定义被调用 | ✅ 已修复 |
| 3 | 中等 | main.py | Enter 键未绑定到输入框 | ✅ 已修复 |
| 4 | 严重 | database.py | integrity_check 结果未读取就判断 | ✅ 已修复 |
| 5 | 中等 | chat.py | 流式异常的 try/except 范围错误 | ✅ 已修复 |
| 6 | 中等 | chat.py | 回调异常被静默吞掉 | ✅ 已修复 |
| 7 | 中等 | workflow_engine.py | 无条件连接被跳过 | ✅ 已修复 |
| 8 | 低 | settings.py | FilePicker 重复追加到 overlay 导致内存泄露 | ✅ 已修复 |
| 9 | 低 | chat.py | 删除后重新加载未刷新 | ✅ 已修复 |
| 10 | 低 | database.py | export/import 目录创建失败 | ✅ 已修复 |

### 第二轮审查（~55 个 Flet 0.85 兼容性 bug + 3 个逻辑 bug）

**Flet 0.85 核心变化**：
- 回调（on_click、on_change、on_long_press 等）不能在构造函数中传入，必须在控件创建后用 `.on_click = fn` 赋值
- `ft.padding.symmetric()` 和 `ft.margin.symmetric()` 被移除，必须用 `ft.Padding(left=, top=, right=, bottom=)` 替代
- `ft.Border` 必须传 top/left/right/bottom 四个 ft.BorderSide，不支持旧 API

**受影响文件**：
- sidebar.py（3 处）✅ 已手动重写
- views/chat.py（~18 处回调 + 逻辑修复）✅ 已手动重写
- views/assistant.py（~18 处 + 逻辑修复）✅ 已手动重写
- views/settings.py（~19 处 + 逻辑修复）✅ 已手动重写
- views/workspace.py（~17 处 + 逻辑修复）✅ 已手动重写

**修复过程中的事故**：
- 写了 3 版自动修复脚本（fix_flet085.py, fix_flet085_v2.py, fix_v3.py），全部失败
- fix_v3.py 正则替换产生了严重语法错误（缺失逗号、错位的冒号等），彻底损坏了 4 个视图文件
- 最终方案：删掉所有修复脚本，手动逐个重写 4 个文件

**3 个逻辑修复**：
1. 流式复制按钮：原来只在第一个 chunk 挂载，修复为流式完成后用完整回复文本挂载复制按钮
2. 温度显示文字：滑块变化时实时更新温度数值
3. workflow_engine.py 异常处理：except Exception: pass → 至少打日志

### 第三轮审查（记录于 2026-07-08，组件化重构前）

> ⚠️ 复核说明（2026-07-13）：以下 bug 是在 `ChatComponent` 组件化重构**之前**记录的。重构后 `chat.py` / `assistant.py` 变为 ChatComponent 的薄包装，因此 #1–#7、#10 的聊天部分已随之修复；#8 升级为下方 N3；#9 仍存在（无害死代码）；#10 的工作区部分仍存在（见 N2）。真正的当前 bug 见下方「第四轮」。

#### 严重问题（会导致崩溃）

| # | 文件 | 行号 | 问题 | 复核结论 |
|---|------|------|------|----------|
| 1 | views/chat.py | 602 | `ai_bubble_container` 可能为 None | ✅ 已由 ChatComponent 的 `_render_reply` 取代，且新版有 `if self.msg_list is None: return` 保护 |

#### 功能缺陷（不会崩溃但功能异常）

| # | 文件 | 行号 | 问题 | 复核结论 |
|---|------|------|------|----------|
| 2 | views/assistant.py | ~140 | Enter 键无法发送消息 | ✅ 已修复（ChatComponent 共用，含 Enter 发送） |
| 3 | views/assistant.py | ~230 | 发送后输入框不自动聚焦 | ✅ 已修复 |
| 4 | views/assistant.py | ~230, ~310 | conversations.updated_at 未更新 | ✅ 已修复（ChatComponent 第 586 行 UPDATE） |
| 5 | views/assistant.py | 167-172 | handle_click 定义后未绑定 | ✅ 已修复（选择模式在组件内统一实现） |
| 6 | views/chat.py | 427-460 | show_context_menu 死代码 | ✅ 已修复（`on_long_press` 已绑定，重新编辑可用） |
| 7 | views/workspace.py | ~378-380 | 无条件路由被丢弃 | ✅ 已修复（保存只要求 `to` 非空） |
| 8 | views/assistant.py | 368 | generate_memory 完全静默失败 | ⚠️ 升级为 N3（方法根本没被调用，记忆功能无效） |
| 9 | main.py | 164-166 | switch_page 中死代码 | 🟡 仍存在（无害，可顺手删） |

#### 架构问题（当前可用但留下隐患）

| # | 文件 | 区域 | 问题 | 复核结论 |
|---|------|------|------|----------|
| 10 | views/assistant.py + chat.py + workspace.py | 多处的 thread 回调 | 后台线程直接操作 Flet UI 控件 | 🟢 聊天部分已用 `page.run_task()` 修复；🔴 工作区 `on_monitor_update` 仍线程不安全（见 N2） |

---

## 六之二、第四轮复核新发现的 Bug（2026-07-13）

> 本轮边读代码边核对，发现第三轮文档未覆盖、且重构未解决的真实缺陷（编号 N1–N7）。

### 严重（可能导致崩溃 / 数据错误）

| # | 文件 | 问题 | 修复状态 |
|---|------|------|----------|
| N1 | database.py:159 `get_db_context` | 外键约束未开启 | ✅ 已修复：`get_db()` 与 `get_db_context()` 连接建立后均加 `PRAGMA foreign_keys=ON`（实测删除对话后 messages 归零） |
| N2 | views/workspace.py:466 `on_monitor_update` | 后台线程直接改 UI | ✅ 已修复：`on_monitor_update` 与单卡 `on_done` 改为通过 `page.run_task()` 切回主线程更新 UI；并补上原缺失的 `_monitor_lock` 定义（否则会 `NameError` 被静默吞掉） |

### 中等（功能异常）

| # | 文件 | 问题 | 修复状态 |
|---|------|------|----------|
| N3 | views/chat_component.py:804 `_generate_memory` | 记忆生成死代码 | ✅ 已修复：在助手回复保存后调用 `_generate_memory()`；并改为「仅对话消息数 > 10 条时生成摘要」，避免短对话频繁消耗 API |
| N4 | ai_client.py:163 `call_ai_tool_loop` | 循环耗尽返回 None | ✅ 已修复：循环结束后强制无 tools 调用，取 `resp.get("content","")` 纯文本；异常时返回兜底提示字符串（不再返回 None/字典） |
| N5 | skill_sandbox.py + skill_registry.py:149 `execute` | 安全沙箱未接线 | ✅ 已修复：`skill_registry.execute` 先 `inspect` 校验参数（保留友好错误），再交给 `skill_sandbox.run_with_safety` 执行（默认 60s 超时 + 异常捕获 + 结果截断） |

### 低（清理 / 功能缺口）

| # | 文件 | 问题 | 修复状态 |
|---|------|------|----------|
| N6 | views/chat_component.py:655/690 | 死代码 | ✅ 已删除：`_update_streaming_ui()`、`_display_final_reply()` |
| N7 | views/settings.py:401 + skill_registry.py:116 | Skill 启用/禁用缺失 | ✅ 已实现：设置页每个 Skill 加开关，状态存 `settings.disabled_skills`，`chat_component` 调用 `get_tools(disabled=...)` 生效 |

---

## 六之三、第五轮修复记录（2026-07-13）

> 本轮在「第四轮复核」基础上，按严重度分批修复全部 N1–N7，并应需求顺带补齐三项功能。

### 修复清单（N1–N7 + #9）

| 项 | 文件 | 改动 |
|----|------|------|
| N1 | database.py | `get_db()` / `get_db_context()` 连接建立后加 `PRAGMA foreign_keys=ON`，使 messages 级联删除生效 |
| N2 | views/workspace.py | `on_monitor_update` 与单卡 `on_done` 改为 `page.run_task()` 切主线程更新 UI；补 `_monitor_lock = threading.Lock()` 定义（原缺失，会导致 `NameError` 被 `except` 吞掉） |
| N3 | views/chat_component.py | 助手回复保存后调用 `_generate_memory()`；新增 `if msg_count <= 10: return` 仅长对话生成摘要 |
| N4 | ai_client.py | `call_ai_tool_loop` 循环耗尽后强制无 tools 调用并取 `resp.get("content","")`；异常返回兜底字符串，杜绝 `None`/`dict` 进 `ft.Markdown` |
| N5 | skill_registry.py | `execute()` 先 `inspect` 校验参数（保留友好错误），再调 `skill_sandbox.run_with_safety()`（默认 60s 超时） |
| N6 | views/chat_component.py | 删除死代码 `_update_streaming_ui()` / `_display_final_reply()` |
| N7 | views/settings.py + chat_component.py | 设置页每个 Skill 加 `ft.Switch` 开关，状态存 `settings.disabled_skills`；`chat_component` 取 `get_tools(disabled=...)` 生效 |
| #9 | main.py | 删除 `switch_page` 中永远走不到的 `if page_key == current_page_key: return` 死代码 |

### 顺带实现的功能（用户确认）

- **删除对话**：`views/history.py` 每张卡片加删除按钮 + 确认弹窗，删除 `conversations` 记录后由 N1 的级联删除清理 `messages`
- **删除工作**：`views/workspace.py` 工作卡片加删除按钮 + 确认弹窗，删除 `workflows` 记录
- **记忆生成时机**：仅对话消息数 > 10 时生成摘要（省 API 调用，符合需求文档「自动生成摘要」语义）

### 验证

- 全量 `py_compile` 通过
- 外键级联：临时库实测删除对话后 `messages` 归零
- Skill 沙箱：临时 skill 实测正常执行 / 参数友好报错 / 超时返回提示（不挂死）/ 禁用后 `get_tools` 排除
- `call_ai_tool_loop`：mock 连续 tool_calls 耗尽轮次后返回字符串（非 None/字典）

---

## 六之四、第六轮修复记录（2026-07-13 晚）

> 用户运行发现：历史页删除对话报 `'Page' object has no attribute 'open'`。
> 根因：项目基于 Flet 0.85，`page.open()` / `page.close()` 是 Flet 0.21+ 才引入的 API，旧版不存在；删除确认弹窗误用了新版写法。

### 兼容性约束（重要）

- **本项目 Flet 版本不支持 `page.open()` / `page.close()`**（Flet 0.21+ 才引入），禁止使用。
- **所有弹窗统一用「自定义 overlay 模态」实现，彻底弃用 `ft.AlertDialog` 与 `page.dialog`**：
  Flet 0.85.3 中 `AlertDialog.open = False` 不能可靠地让弹窗消失（实测：弹窗能弹出、删除能跑，
  但点「取消/删除」后弹窗卡住不消失）。正确做法——用 `ft.Container` 自己拼模态：
  - 遮罩：`ft.Container(expand=True, bgcolor="rgba(0,0,0,0.45)", on_click=关闭, content=ft.Column([卡片], expand=True, alignment=MainAxisAlignment.CENTER, horizontal_alignment=CrossAxisAlignment.CENTER))`
  - 卡片：`ft.Container(content=ft.Column([...]), padding/border_radius/bgcolor, width=360)`（按内容自适应高度）
  - 打开：`page.overlay.append(modal); page.update()`
  - 关闭：`page.overlay.remove(modal); page.update()`（遮罩点击、取消、确认按钮都调同一个关闭函数）
  - **关键坑（第九→十一轮）**：Flet 0.85.3 的 overlay 场景下，`Container.alignment`、`Stack([遮罩,卡片])` 居中都会失效（卡片被竖向拉满）。退而用「外层 Container 撑满屏 + 内层 `Column(expand=True, MainAxisAlignment.CENTER)` 包卡片」后竖向居中了，但**水平方向仍飞到最左**——因为 `Column.horizontal_alignment`（交叉轴对齐）在此版本同样失效。最终可靠做法：**只用主轴对齐**——外层 `Column(alignment=MainAxisAlignment.CENTER)` 负责竖直居中，内层再套一层 `Row(alignment=MainAxisAlignment.CENTER)` 负责水平居中（Row 主轴=水平，Column 主轴=垂直，两者主轴对齐在此版本均有效）。卡片保持 width=360、内容高度、完全居中。
- **`ft.Icons` 枚举在本版本是损坏的整数值（非字符串图标名）**，禁止用于 `IconButton`/`Icon` 的图标。
  凡需要图标按钮，改用 `ft.Container(content=ft.Text("emoji"), on_click=..., ink=True)` 等文字+容器方案。
- **`ft.SnackBar` 底部提示条的显示时机**：Flet 0.85.3 不能在「同一次 `page.update()` 里」既 `overlay.append(snack)` 又 `snack.open=True`——客户端在控件尚未挂载时收到 open=True 不会触发弹出动画，结果提示卡住、要等下一次页面更新才被 flush 出来（表现为"操作很久之后才蹦出提示"）。正确写法必须**两步更新**：
  `page.overlay.append(snack); page.update()`（先挂载）→ `snack.open = True; page.update()`（再打开，立即弹出）。
  涉及位置：`history.py` / `workspace.py` / `settings.py` 的 `show_snack` 助手，以及 `chat_component.py` 的错误提示与复制提示。
- 项目原有的 `chat_component.py`、`main.py` 的弹窗/图标写法部分已过时，新代码按上述约束。

### 修复清单

| 文件 | 问题 | 改动 |
|------|------|------|
| views/history.py | 删除弹窗用 `page.open(dlg)` / `page.close(dlg)`（新版 API，运行报 AttributeError） | 改为 `page.dialog = dlg; dlg.open = True` 打开；新增 `close_dialog()` 辅助函数关闭 |
| views/workspace.py | 删除弹窗不仅用了 `page.open(dlg)`，且 `dlg` 与 `close_dialog` 两个对象**从未定义**（上轮编辑漏写），点删除会直接 `NameError` | 补 `dlg = ft.AlertDialog(modal=True)` 与 `close_dialog()` 定义，打开改为旧版写法 |

### 验证

- 全局 Grep 已无 `page.open(` / `page.close(` 残留
- `py_compile views/history.py views/workspace.py` 通过

### 后续补充：删除按钮"点了没动静"——两次修复的真正根因

> 第六轮修复 `page.open` 报错后，用户运行点击删除按钮仍无反应。先后尝试了两种解释，最终定位：

**第一次解释（事件冒泡，已证伪）**：以为删除按钮嵌在带 `on_click` 的卡片里，点击冒泡触发了打开交互冲掉弹窗。
于是做了"卡片整体不绑定 on_click、打开交互收敛到头像/文本/箭头、删除按钮独立"的结构分离。
→ 用户运行后仍没动静，**说明不是冒泡**。

**真正根因（Flet 0.85.3 的两个底层坑，经系统 Python 3.10 + Flet 0.85.3 实测确认）**：
1. **`ft.Icons` 枚举是损坏的整数值**：`ft.Icons.DELETE_OUTLINE` 在此版本取值为 `67416`（整数 codepoint），
   不是字符串图标名。Flet 0.85 的 `IconButton(icon=整数枚举)` 渲染异常，删除按钮图标不可见/点击区异常，
   看起来"点了没反应"。（`ft.icons` 模块在此版本也没有 `delete_outline` 等属性；`ft.Colors` 枚举正常是字符串值。）
   注意：聊天发送按钮 `ft.Icons.SEND` 同为枚举却能点，是因为 `IconButton` 点击本身可用，但图标同样不正常。
2. **`page.dialog` 弹窗在此版本不稳定**：`page.dialog = dlg; dlg.open=True; page.update()` 写法与 `main.py`
   异常弹窗一致，但删除场景中弹窗不弹出，故"没动静"。

**第七轮修复（2026-07-13 晚，接第六轮）**：
- 删除按钮（历史页 / 工作区列表卡片 / 编排面板内删除卡片 / 删除条件分支 / 删除工作）
  全部由 `ft.IconButton(ft.Icons.DELETE_OUTLINE, ...)` 改为
  `ft.Container(content=ft.Text("🗑️"), on_click=..., tooltip=..., ink=True, padding=..., border_radius=...)`。
  用 emoji 文字 + Container 触发，**彻底绕开 `ft.Icons` 枚举渲染问题**，图标可见、点击可靠。
- 删除确认弹窗由 `page.dialog` 改为 **`page.overlay.append(dlg)` + `dlg.open=True`** 方式
  （比 `page.dialog` 槽更底层、所有 Flet 版本都稳）；关闭时 `dlg.open=False; page.update(); page.overlay.remove(dlg)`。

**全局影响提示**：本项目所有 `ft.Icons.X` 图标（发送、搜索、复制、折叠、节点面板、加号等）在 0.85.3 下
都是整数枚举，图标显示可能异常（空白/错误符号），但 `IconButton` 点击功能正常（发送按钮可用为证）。
若要彻底修复图标显示，建议升级 Flet 到 0.21+（会引入 `ft.Icons` 枚举字符串值、支持 `page.open` 等），
  但需同步适配所有弹窗/图标 API——属于较大的版本迁移，需单独评估。

### 第八轮补充：弹窗能弹出/删除，但点取消/删除后不消失

> 第七轮后用户运行确认：删除弹窗能弹出、删除也能执行，但点「取消」或「删除」后弹窗一直卡着不消失。

**根因**：第七轮把删除确认弹窗从 `page.dialog` 改成了 `page.overlay.append(dlg) + dlg.open=True`，
关闭用 `dlg.open=False; page.update(); page.overlay.remove(dlg)`。但在 Flet 0.85.3 里，
`AlertDialog.open = False` 并不能可靠地触发弹窗隐藏——`open` 属性在「手动塞进 overlay」这种非标准用法下失效，
结果弹窗始终停留在屏幕上。

**第八轮修复（接第七轮）**：彻底弃用 `ft.AlertDialog`，改为**完全自定义的 overlay 模态弹窗**。
- 结构：外层 `ft.Container(expand=True, bgcolor="rgba(0,0,0,0.45)", alignment=ft.Alignment(0,0), on_click=关闭, content=卡片)`，卡片用 `ft.Container` + `ft.Column` 拼装按钮（居中且按内容自适应高度，不会拉满全屏）。
- 关闭函数只做一件事：`page.overlay.remove(modal); page.update()`，不再依赖任何 `open` 属性——任何 Flet 版本都 100% 生效。
- 覆盖位置：
  - `views/history.py` 删除对话确认弹窗
  - `views/workspace.py` 删除工作确认弹窗
  - `views/chat_component.py` 消息右键菜单（复制/重新编辑/选择删除）
  - `main.py` 页面切换出错时的错误弹窗（原本连关闭按钮都没有，已补「知道了」按钮）
- 四个弹窗现统一为同一套模态结构 / 关闭逻辑，行为一致：点取消、点遮罩、点确认后弹窗都会立刻消失。

**验证（第八轮）**：
- 全局 Grep：`views/*.py`、`main.py` 已无 `AlertDialog` / `page.dialog` 残留（仅文档注释保留）
- `py_compile main.py views/*.py` 通过

### 第九轮补充：弹窗变成"竖长条"

> 第八轮后用户运行确认：弹窗能正常弹出且能关闭，但形状是「从上到下的竖长方形」而不是居中的小弹窗。

**根因**：第八轮用 `ft.Stack([半透明遮罩, 居中卡片])` 居中卡片，但 Flet 0.85.3 的 `Stack` 会把非定位子控件（卡片）在垂直方向拉满整个可用高度，于是卡片变成一条竖长条。

**第九轮修复**：弃用 `Stack` 居中，改用一个外层 `ft.Container` 当遮罩并直接 `alignment=ft.Alignment(0,0)` 居中卡片（卡片按内容自适应高度）。`views/history.py`、`views/workspace.py`、`views/chat_component.py`、`main.py` 四处弹窗统一改为该写法。

**第十轮修复（接第九轮）**：实测第九轮的 `Container(expand=True, alignment=ft.Alignment(0,0))` 在 overlay 场景下 `alignment` 仍失效，卡片被竖向拉满成「360 宽、整屏高」竖长条。最终改法：**外层 `Container` 撑满屏 + 内层 `Column(expand=True, MainAxisAlignment.CENTER, CrossAxisAlignment.CENTER)` 包卡片**，卡片保持 width=360、内容高度、居中显示。四处弹窗同步更新。

**验证（第十轮）**：`py_compile main.py views/*.py` 通过。

### 验证（第七轮）
- `py_compile views/history.py views/workspace.py` 通过
- 全局 Grep：history.py / workspace.py 删除相关已无 `ft.Icons` / `page.dialog` 残留（仅注释保留）
- 实测确认：`ft.Icons.DELETE_OUTLINE` 值为整数枚举、`ft.icons` 模块无 delete 属性、
  `ft.Colors.RED_400` 为正常字符串枚举、`ft.WEB_BROWSER` 在此版本不存在（无法 headless 跑 GUI，故采用最底层 overlay 方案）

---

## 七、打包配置（build.spec）

- **入口**：main.py
- **数据文件**：skills/、resources/、flet_web/web/（~17MB 前端资源）
- **隐藏导入**：flet、flet_desktop、flet_web、fastapi、uxorn、第三方库（requests、docx、openpyxl、fitz 等）
- **排除**：tkinter、matplotlib、numpy、scipy、pandas 等大库
- **console=False**（不显示黑窗口）
- **图标**：resources/app/app_icon.png
- **输出**：dist/无敌.exe

---

## 八、当前状态摘要

### 已完成 ✅
- [x] 基本框架（Flet + 侧边栏 + 页面路由）
- [x] 聊天窗口（消息气泡、流式输出、Markdown、复制、搜索、节点面板）
- [x] 助手页面（长期记忆对话 + 自动记忆摘要）
- [x] 工作区页面（工作流创建、卡片串联编辑、执行监控）
- [x] 设置页面（模型/外观/智能体/Skill/数据/系统）
- [x] 首页 + 关于页面
- [x] 数据库完整 schema + 备份/恢复机制
- [x] 资源自定义系统（图片替换、预设模板）
- [x] Skill 插件系统（.py 文件导入）
- [x] 9 个内置 Skill 文件
- [x] 4 个人设预设模板
- [x] Flet 0.85 兼容性（全部回调提取到构造函数外）
- [x] PyInstaller 打包配置
- [x] uxorn crash 修复（sys.stdout/stdin 保护）
- [x] 选择模式 + 批量删除
- [x] 重新编辑逻辑（`on_long_press` → `show_context_menu` → 重新编辑，可用）
- [x] 日志系统
- [x] 删除对话（历史页卡片删除按钮 + 确认弹窗，外键级联清消息，依赖 N1）
- [x] 删除整个工作（工作区卡片删除按钮 + 确认弹窗）
- [x] 设置页 Skill 启用/禁用真正生效（开关 → `settings.disabled_skills` → `get_tools(disabled=...)`）

### 待修复 🔧（已全部修复，详见 §六之二 / §六之三）

> 2026-07-13 已完成第四轮复核发现的全部 N1–N7 修复，并顺带实现「删除对话 / 删除工作」「Skill 启用禁用」「记忆仅长对话生成」：
> - **N1** database 每个连接开启 `PRAGMA foreign_keys=ON`（级联删除生效）
> - **N2** workspace 监控/单卡回调改 `page.run_task()`，补 `_monitor_lock` 定义
> - **N3** 接线 `_generate_memory`，仅消息数 > 10 时生成摘要
> - **N4** `call_ai_tool_loop` 耗尽轮次返回纯文本/兜底，不再返回 None/字典
> - **N5** `skill_registry.execute` 接 `run_with_safety` 超时保护
> - **N6** 删除两处死代码
> - **N7** Skill 启用/禁用开关真正生效
> - **#9** 删除 `switch_page` 死代码

### 待开发 📋（功能规划）
- [x] 历史对话页：流式换行布局 + 卡片尺寸输入 + 重命名 + 自动排列 + 搜索（拖拽因 Flet 0.85.3 的 GestureDetector 不可用已移除，改用尺寸+自动排列）
- [ ] 托盘最小化功能（关闭行为 = tray）
- [ ] 开机自启实现
- [ ] 悬浮窗实时翻译
- [ ] Skill 社区商店
- [ ] 移动端适配
- [ ] 暗色模式
- [ ] 自动化定时任务（阶段1需求 #4，每天定时搜 AI 热点等）

### 已知限制
- WEB_BROWSER 模式：启动时会打开浏览器标签页，不是原生窗口（FLET_APP 需要下载 Flutter 客户端，用户网络无法访问 GitHub）
- 跨线程 UI 操作：聊天组件与工作区均已通过 `page.run_task()` 切回主线程更新 UI（N2 已修）
- 重新编辑功能：已可用（`on_long_press` → `show_context_menu` → 重新编辑）
- 助手长期记忆：已生效，仅对话消息数 > 10 时生成摘要（N3 已修）
- Skill 安全：已接线 `run_with_safety`，第三方 Skill 执行默认 60s 超时 + 异常捕获（N5 已修）
- 弹窗：已统一改用「自定义 overlay 模态」——彻底弃用 `AlertDialog`/`page.dialog`（第六→十二轮修复，规避 Flet 0.85.3 关闭不可靠、居中失效等问题）。结构为外层 `Container(expand + 半透明遮罩 + 主轴对齐居中)` 包卡片，关闭 `page.overlay.remove(modal)`，不依赖 `open` 属性
- 历史页布局：固定宽度「流式换行」（`ft.Row(wrap=True)`，仅上下滚动，无横向滚动、无拖拽）。`GestureDetector` 跟手拖拽在 Flet 0.85.3 实测不可用，已彻底移除；改用「⤢ 改尺寸 + 📐 自动排列」组织布局。尺寸调节用 ⤢ 按钮弹窗输入「列×行」（吸附整格，新建默认 1×1）。卡片显示顺序由 `card_row, card_col` 决定，数据库侧 `ensure_no_overlap`/`auto_arrange` 仍写这两个字段作为排序键。

---

## 九、运行和开发

### 开发运行
```bash
cd D:\4.9\xuexi\A\wudi
python main.py
# 自动打开浏览器访问 http://localhost:8550
```

### 语法检查
```bash
python -m py_compile views/chat.py
python -m py_compile views/assistant.py
# 等等...
```

### 打包
```bash
cd D:\4.9\xuexi\A\wudi
pyinstaller build.spec
# 输出：dist/无敌.exe
```

---

## 十、给未来继续开发者的备注

1. **Flet 0.85 的回调规则**：永远不要写 `ft.Button(on_click=fn)`，必须写成 `btn = ft.Button(...); btn.on_click = fn`。下个版本如果 Flet 修复了这个破事可以改回来。
2. **chat.py 和 assistant.py 已重构为 ChatComponent 的薄包装**：2026-07 的组件化把聊天逻辑统一抽到 `views/chat_component.py` 的 `ChatComponent` 类，两个页面只负责创建组件并传参（`assistant` 传 `enable_memory=True`）。修聊天相关 bug 只需改 `chat_component.py` 一处。
3. **ai_client.py 的 build_context() 仍未被调用**：实际上下文拼接在 `views/chat_component.py` 的 `_do_ai_call()` 里自行实现（含工具描述注入、token 滚动窗口、记忆注入）。可保留作参考，或在后续统一复用 build_context 以消除重复。
4. **数据库的 cascade delete（级联删除）**：删除 conversations 记录会自动删除对应的 messages，但注意 assistant.py 用的是硬编码 __assistant__ ID，不会被级联删除。
5. **resources/README.txt** 详细写了怎么自定义图标和背景，用户不需要看代码就能换图。
6. **用户英语不好**：所有变量名、函数名尽量用英文但所有注释、提示文字用中文。
7. **历史页布局调整（2026-07-13 第十三→十六轮）**：`views/history.py` 先重写为 8 列 `Stack` 绝对定位栅格（拖拽用 `GestureDetector`，实测 Flet 0.85.3 不可用），后改为**固定宽度流式换行布局**（`ft.Row(wrap=True)`，仅上下滚动）并**彻底移除拖拽**，改用「⤢ 改尺寸 + 📐 自动排列」组织布局；卡片显示顺序由 `card_row, card_col` 决定，`ensure_no_overlap`/`auto_arrange` 仍写这两个字段作排序键；查询 `ORDER BY card_row, card_col`。新建对话默认 1×1（由 `chat.py` 写入 + `find_empty_grid_slot` 分配位置）。
