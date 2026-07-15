"""无敌 AI — 数据库初始化和基础操作"""

import sqlite3
import os
import shutil
import uuid
import json
from datetime import datetime
from contextlib import contextmanager


# === 设置缓存（模块级，避免频繁读取设置时反复开数据库连接）===
# get_setting 命中缓存直接返回；set_setting 写入时同步更新；
# 导入/清空数据后调用 invalidate_settings_cache() 强制失效，确保读到新库。
_setting_cache = {}


def invalidate_settings_cache():
    """清空设置缓存（导入数据 / 清空数据后调用，强制下次读取落到数据库）"""
    _setting_cache.clear()


# 数据库文件路径（基于脚本 / exe 所在目录，不依赖当前工作目录）
import sys
if getattr(sys, "frozen", False):
    # PyInstaller onefile：数据写在 exe 旁边
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(_BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "wudi.db")
BACKUP_PATH = os.path.join(DATA_DIR, "wudi_backup.db")


def _ensure_data_dir():
    """确保 data/ 目录存在"""
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR)


def init_db():
    """初始化数据库：创建目录、建库、建表、备份"""
    _ensure_data_dir()

    # 如果数据库已存在，先备份再检查
    if os.path.exists(DB_PATH):
        try:
            # 尝试打开验证完整性
            conn = sqlite3.connect(DB_PATH)
            result = conn.execute("PRAGMA integrity_check").fetchone()
            conn.close()
            if result is None or result[0] != "ok":
                msg = f"数据库完整性检查未通过: {result[0]}" if result else "数据库完整性检查未通过: 无法读取"
                raise Exception(msg)
            # 更新备份
            shutil.copy2(DB_PATH, BACKUP_PATH)
        except Exception:
            # 数据库损坏，从备份恢复
            if os.path.exists(BACKUP_PATH):
                shutil.copy2(BACKUP_PATH, DB_PATH)
                print("[数据库] 已从备份恢复")
            else:
                # 备份也没有，删掉重建
                os.remove(DB_PATH)
                print("[数据库] 数据库文件损坏且无备份，已重建")

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")       # WAL 模式提高并发性能
    conn.execute("PRAGMA foreign_keys=ON")         # 启用外键约束

    cursor = conn.cursor()

    # === 对话卡片表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            agent_avatar TEXT DEFAULT 'default.png',
            system_prompt TEXT DEFAULT '',
            card_col INTEGER DEFAULT 0,
            card_row INTEGER DEFAULT 0,
            card_width INTEGER DEFAULT 2,
            card_height INTEGER DEFAULT 1,
            code_interpreter INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    # 迁移：旧数据库的 conversations 表可能没有 code_interpreter 列，补上
    try:
        cursor.execute("SELECT code_interpreter FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN code_interpreter INTEGER DEFAULT 0")

    # 迁移：分支树用 —— 父子对话关系 + 分支标签（旧库可能没有，补上；缺省 NULL）
    try:
        cursor.execute("SELECT parent_conv_id FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN parent_conv_id TEXT")
    try:
        cursor.execute("SELECT branch_label FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN branch_label TEXT")

    # === 消息表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            token_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        )
    """)

    # === 助手记忆摘要表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS assistant_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    # === 工作流表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            cards_json TEXT DEFAULT '[]',
            connections_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)

    # === 全局设置表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # === 本地知识库（RAG）：知识库主表 + 文本分块表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS knowledge_bases (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS kb_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kb_id TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT DEFAULT '',
            meta_json TEXT DEFAULT '{}',
            FOREIGN KEY (kb_id) REFERENCES knowledge_bases(id) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_kb_chunks_kb
        ON kb_chunks(kb_id)
    """)
    # 多对多：对话 ↔ 知识库（一个对话可勾选多个知识库用于 RAG）
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS conversation_kbs (
            conv_id TEXT NOT NULL,
            kb_id TEXT NOT NULL,
            PRIMARY KEY (conv_id, kb_id),
            FOREIGN KEY (conv_id) REFERENCES conversations(id) ON DELETE CASCADE,
            FOREIGN KEY (kb_id) REFERENCES knowledge_bases(id) ON DELETE CASCADE
        )
    """)

    # 迁移：旧数据库的 conversations 表可能没有知识库开关列，补上
    try:
        cursor.execute("SELECT kb_enabled FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN kb_enabled INTEGER DEFAULT 0")
    try:
        cursor.execute("SELECT kb_id FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN kb_id TEXT DEFAULT ''")

    # 迁移：kb_chunks 增加 embedding 向量列（语义检索用；旧数据该列为 NULL，退回纯 BM25）
    try:
        cursor.execute("SELECT embedding FROM kb_chunks LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE kb_chunks ADD COLUMN embedding BLOB")

    # 迁移：旧版「一个对话只能绑一个知识库」(conversations.kb_id) 平滑过渡到
    # 新的多对多表 conversation_kbs（一个对话可勾选多个知识库）。
    # 只跑一次（用 settings.kb_multi_migrated 标记）；旧 kb_id 列保留不删，避免动大表结构。
    try:
        cursor.execute("SELECT value FROM settings WHERE key='kb_multi_migrated'")
        migrated = cursor.fetchone()
    except sqlite3.OperationalError:
        migrated = None
    if not migrated or migrated[0] != "1":
        try:
            cursor.execute(
                "SELECT id, kb_id FROM conversations "
                "WHERE kb_enabled=1 AND kb_id IS NOT NULL AND kb_id != ''"
            )
            for (cid, kid) in cursor.fetchall():
                cursor.execute(
                    "INSERT OR IGNORE INTO conversation_kbs (conv_id, kb_id) VALUES (?, ?)",
                    (cid, kid),
                )
            cursor.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES ('kb_multi_migrated', '1')")
            conn.commit()
        except Exception:
            # 迁移失败不阻断启动，下次启动重试
            pass

    # 迁移：对比模式开关列（多模型同屏对比）
    try:
        cursor.execute("SELECT compare_mode FROM conversations LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE conversations ADD COLUMN compare_mode INTEGER DEFAULT 0")

    # === 多模型同屏对比 模型表 ===
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS models (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            api_url TEXT DEFAULT '',
            api_key TEXT DEFAULT '',
            model_name TEXT DEFAULT '',
            temperature REAL DEFAULT 0.7,
            enabled INTEGER DEFAULT 1,
            created_at TEXT NOT NULL
        )
    """)
    # 迁移：旧库可能没有 enabled 列
    try:
        cursor.execute("SELECT enabled FROM models LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute("ALTER TABLE models ADD COLUMN enabled INTEGER DEFAULT 1")

    # === 创建消息表索引（加速按卡片 ID 查询消息） ===
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_messages_conv
        ON messages(conversation_id, created_at DESC)
    """)

    conn.commit()
    conn.close()

    # 初始化默认设置（如果不存在的话）
    _init_default_settings()

    # 初始化默认对比模型（首次运行、表为空时写入 2 个，开箱即可对比）
    _init_default_models()

    # 初始化后清空设置缓存，确保首次读取拿到刚写入的默认值
    invalidate_settings_cache()

    print("[数据库] 初始化完成")


def _init_default_settings():
    """写入默认设置（已存在的 Key 不覆盖）"""
    defaults = {
        "api_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model_name": "deepseek-chat",
        "temperature": "0.7",
        "context_length": "20",
        "context_window": "64000",     # 单轮上下文 token 上限（用于截断历史，按模型填）
        "theme_color": "#00BFA5",
        "close_behavior": "tray",        # tray（最小化到托盘） / exit（直接退出）
        "auto_start": "false",
        "assistant_prompt": "你是一个全能的 AI 助手，名叫'无敌'。你友好、耐心、知识渊博。",
        "assistant_avatar": "assistant.png",
        # === 译球（悬浮翻译）专属配置 ===
        # 译球的 API 地址 / API Key 直接复用上面的 api_url / api_key（同一 wudi.db）。
        "translator_mode": "ocr",            # ocr=本地识别+翻译(默认) / vision=视觉模型看图翻译
        "translator_vision_model": "",       # 视觉模型名（留空用默认 deepseek-v4-flash）
        "translator_mock": "true",           # true=演示模式（不调接口，用假数据验证外观）
        "translator_api_url": "",            # 译球独立 API 地址（留空=复用『模型设置』）
        "translator_api_key": "",            # 译球独立 API Key（留空=复用『模型设置』）
        "translator_model": "",              # 译球文本翻译模型（留空=复用『模型设置』的 model_name）
    }
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    for key, value in defaults.items():
        cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            (key, value)
        )
    conn.commit()
    conn.close()


def _init_default_models():
    """首次运行（models 表为空）时，写入 2 个默认模型，开箱即可对比。

    模型 1 复用全局默认配置（用户在「模型设置」里填的 Key）；
    模型 2 用 DeepSeek 推理模型（复用同一把 Key）。
    这样用户只要填过一次 Key，对比功能就能直接跑，无需额外配置。
    """
    try:
        with get_db_context() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
            if cnt > 0:
                return
            now = now_str()
            # 主模型（默认）三个字段留空：调用时自动回退到『模型设置』里的全局配置，
            # 这样用户在设置页改 Key / 模型，对比的「主模型」会跟着变（而非写死首次运行快照）。
            conn.execute(
                "INSERT INTO models (id, name, api_url, api_key, model_name, temperature, enabled, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (new_id(), "主模型（默认）", "", "", "", 0.7, 1, now),
            )
            conn.execute(
                "INSERT INTO models (id, name, api_url, api_key, model_name, temperature, enabled, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (new_id(), "DeepSeek 推理", "https://api.deepseek.com/v1", g_key,
                 "deepseek-reasoner", 0.7, 1, now),
            )
            conn.commit()
    except Exception:
        # 默认模型缺失不影响主流程
        pass


def get_db():
    """获取数据库连接（调用方用完记得 close）"""
    conn = sqlite3.connect(DB_PATH)
    # 每个新连接都要单独开启外键约束（PRAGMA 不继承，且 init_db 的连接已关闭）
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def get_db_context():
    """获取数据库连接的上下文管理器，自动关闭（推荐使用）"""
    conn = sqlite3.connect(DB_PATH)
    # 让 ON DELETE CASCADE 对所有业务连接生效（messages 随 conversations 删除）
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()


def get_setting(key, default=None):
    """读取一个设置项（带模块级缓存，set_setting 时自动失效）"""
    if key in _setting_cache:
        return _setting_cache[key]
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key=?", (key,))
    row = cursor.fetchone()
    conn.close()
    if row:
        _setting_cache[key] = row[0]
        return row[0]
    return default


def set_setting(key, value):
    """写入一个设置项（同时更新缓存）"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (key, value)
    )
    conn.commit()
    conn.close()
    _setting_cache[key] = value


def get_disabled_skills():
    """返回被禁用的技能名集合（读 settings.disabled_skills，解析失败返回空集）。"""
    raw = get_setting("disabled_skills", "[]")
    try:
        return set(json.loads(raw))
    except (json.JSONDecodeError, TypeError):
        return set()

def set_disabled_skills(disabled_set):
    """写入被禁用的技能名集合（排序后存 JSON，保证存储稳定、便于对比）。"""
    set_setting("disabled_skills", json.dumps(sorted(disabled_set)))


# === 多模型同屏对比：models 表增删改查 ===

def get_all_models():
    """返回全部对比模型（按创建时间正序），每项是一个 dict。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, name, api_url, api_key, model_name, temperature, enabled "
            "FROM models ORDER BY created_at ASC, id ASC"
        ).fetchall()
    return [
        {
            "id": r[0], "name": r[1], "api_url": r[2] or "", "api_key": r[3] or "",
            "model_name": r[4] or "", "temperature": float(r[5]) if r[5] is not None else 0.7,
            "enabled": bool(r[6]),
        }
        for r in rows
    ]


def get_enabled_models():
    """返回所有『已启用』的对比模型（供对比模式并发调用）。"""
    return [m for m in get_all_models() if m["enabled"]]


def add_model(name, api_url="", api_key="", model_name="", temperature=0.7):
    """新增一个对比模型，返回新记录 id。"""
    mid = new_id()
    with get_db_context() as conn:
        conn.execute(
            "INSERT INTO models (id, name, api_url, api_key, model_name, temperature, enabled, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (mid, name, api_url, api_key, model_name, float(temperature), 1, now_str()),
        )
        conn.commit()
    return mid


def update_model(mid, **fields):
    """更新某个对比模型的字段（name/api_url/api_key/model_name/temperature/enabled）。"""
    allowed = {"name", "api_url", "api_key", "model_name", "temperature", "enabled"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    sets = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [mid]
    with get_db_context() as conn:
        conn.execute(f"UPDATE models SET {sets} WHERE id=?", vals)
        conn.commit()


def delete_model(mid):
    """删除某个对比模型。"""
    with get_db_context() as conn:
        conn.execute("DELETE FROM models WHERE id=?", (mid,))
        conn.commit()


def get_conversation_field(conv_id, col, default=None):
    """读取 conversations 表的任意一列（供对比模式等读取对话级开关）。"""
    try:
        with get_db_context() as conn:
            row = conn.execute(f"SELECT {col} FROM conversations WHERE id=?", (conv_id,)).fetchone()
        return row[0] if row else default
    except Exception:
        return default


# === 对话 / 消息 增删改查（收口，避免散落各 view 重复写 SQL） ===

def append_message(conv_id, role, content):
    """往对话追加一条消息，并顺带刷新该对话的 updated_at。

    自身开启一个短事务并提交；调用方无需管理连接与提交。
    role 用 'user' / 'assistant'；created_at 由本函数统一生成。
    """
    now = now_str()
    with get_db_context() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (conv_id, role, content, now),
        )
        conn.execute(
            "UPDATE conversations SET updated_at=? WHERE id=?",
            (now, conv_id),
        )
        conn.commit()

def delete_conversation(conv_id):
    """删除单个对话（依赖 ON DELETE CASCADE 连带删除其消息）。"""
    with get_db_context() as conn:
        conn.execute("DELETE FROM conversations WHERE id=?", (conv_id,))
        conn.commit()

def delete_conversations(ids):
    """批量删除对话（ids 为列表/元组；空则跳过）。"""
    if not ids:
        return
    placeholders = ",".join("?" * len(ids))
    with get_db_context() as conn:
        conn.execute(
            f"DELETE FROM conversations WHERE id IN ({placeholders})", tuple(ids))
        conn.commit()

def delete_messages(ids):
    """批量删除消息（ids 为列表/元组；空则跳过）。"""
    if not ids:
        return
    placeholders = ",".join("?" * len(ids))
    with get_db_context() as conn:
        conn.execute(
            f"DELETE FROM messages WHERE id IN ({placeholders})", tuple(ids))
        conn.commit()

def delete_messages_from(conv_id, from_id):
    """删除某对话中 id >= from_id 的所有消息（重新编辑模式用）。"""
    with get_db_context() as conn:
        conn.execute(
            "DELETE FROM messages WHERE conversation_id=? AND id >= ?",
            (conv_id, from_id),
        )
        conn.commit()

def rename_conversation(conv_id, name):
    """重命名对话。"""
    with get_db_context() as conn:
        conn.execute(
            "UPDATE conversations SET name=? WHERE id=?",
            (name, conv_id),
        )
        conn.commit()


def now_str():
    """返回当前时间的 ISO 格式字符串"""
    return datetime.now().isoformat(timespec="seconds")


def new_id():
    """生成一个短 UUID（全局唯一 ID）"""
    return uuid.uuid4().hex[:12]


def backup_db():
    """手动触发备份"""
    _ensure_data_dir()
    if os.path.exists(DB_PATH):
        shutil.copy2(DB_PATH, BACKUP_PATH)
        return True
    return False


def export_data(output_path):
    """导出数据为 zip 文件"""
    import zipfile
    _ensure_data_dir()
    if not os.path.exists(DB_PATH):
        return False
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(DB_PATH, "wudi.db")
    return True


def import_data(zip_path):
    """从 zip 文件导入数据"""
    import zipfile
    _ensure_data_dir()
    if not os.path.exists(zip_path):
        return False
    # 先备份当前数据
    if os.path.exists(DB_PATH):
        backup_db()
    with zipfile.ZipFile(zip_path, "r") as zf:
        # 防 Zip Slip：不信任 zip 内部路径，固定以 "wudi.db" 为文件名、
        # 写入 DATA_DIR 内，杜绝恶意 zip 把文件写到目录外。
        os.makedirs(DATA_DIR, exist_ok=True)
        target = os.path.abspath(os.path.join(DATA_DIR, "wudi.db"))
        with zf.open("wudi.db") as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    invalidate_settings_cache()  # 导入后强制失效缓存，避免读到旧的 ApiKey 等设置
    return True


# === 栅格辅助函数（历史页 8 列整数栅格用） ===

def find_empty_grid_slot(conn, num_cols=8):
    """在栅格中找第一个未被占用的单元格 (col, row)，行优先扫描。
    排除助手系统对话 __assistant__（它不显示在历史网格里，也不占用普通卡片空位）。
    返回 (col, row)。"""
    cursor = conn.cursor()
    rows = cursor.execute(
        "SELECT card_col, card_row, card_width, card_height "
        "FROM conversations WHERE id != '__assistant__'"
    ).fetchall()
    occupied = set()
    for (c, r, w, h) in rows:
        w = max(1, int(w or 1))
        h = max(1, int(h or 1))
        for cc in range(int(c), int(c) + w):
            for rr in range(int(r), int(r) + h):
                occupied.add((cc, rr))
    row = 0
    while True:
        for col in range(num_cols):
            if (col, row) not in occupied:
                return (col, row)
        row += 1


def ensure_no_overlap(conn, num_cols=8):
    """检测卡片栅格位置冲突（多张卡叠在同一格），把冲突卡重排到书架空位并写回。
    用于整理历史遗留数据——早期创建的卡片都默认在 (0,0)，会重叠。"""
    cursor = conn.cursor()
    rows = cursor.execute(
        "SELECT id, card_col, card_row, card_width, card_height "
        "FROM conversations WHERE id != '__assistant__' ORDER BY created_at"
    ).fetchall()
    occupied = set()
    for (cid, c, r, w, h) in rows:
        w = max(1, int(w or 1))
        h = max(1, int(h or 1))
        c = int(c or 0)
        r = int(r or 0)
        conflict = any(
            (cc, rr) in occupied
            for cc in range(c, c + w) for rr in range(r, r + h)
        )
        if conflict:
            new_row = 0
            placed = False
            while not placed:
                for nc in range(num_cols):
                    fits = all(
                        (cc, rr) not in occupied
                        for cc in range(nc, nc + w) for rr in range(new_row, new_row + h)
                    )
                    if fits:
                        cursor.execute(
                            "UPDATE conversations SET card_col=?, card_row=? WHERE id=?",
                            (nc, new_row, cid),
                        )
                        c, r = nc, new_row
                        placed = True
                        break
                if not placed:
                    new_row += 1
        for cc in range(c, c + w):
            for rr in range(r, r + h):
                occupied.add((cc, rr))
    conn.commit()


def auto_arrange(conn, num_cols=8):
    """把所有普通对话卡片按各自当前尺寸紧凑重排（行优先贪心装箱），填补改小卡片后留下的空隙。
    每次都从 (0,0) 起逐张放置，保证网格紧凑无空洞；顺序按 created_at 稳定。"""
    cursor = conn.cursor()
    rows = cursor.execute(
        "SELECT id, card_width, card_height "
        "FROM conversations WHERE id != '__assistant__' ORDER BY created_at, card_row, card_col"
    ).fetchall()
    occupied = set()
    for (cid, w, h) in rows:
        w = max(1, int(w or 1))
        h = max(1, int(h or 1))
        placed = False
        row = 0
        while not placed:
            for col in range(num_cols):
                fits = all(
                    (cc, rr) not in occupied
                    for cc in range(col, col + w) for rr in range(row, row + h)
                )
                if fits:
                    cursor.execute(
                        "UPDATE conversations SET card_col=?, card_row=? WHERE id=?",
                        (col, row, cid),
                    )
                    for cc in range(col, col + w):
                        for rr in range(row, row + h):
                            occupied.add((cc, rr))
                    placed = True
                    break
            if not placed:
                row += 1
    conn.commit()


# === 对话分支树（Branching Tree）===
# 思路：把"分叉"实现成「复制历史到一条新兄弟对话」，用 conversations.parent_conv_id
# 把新对话挂到源对话上，形成一棵树。消息本身不跨对话连边（各对话自管自己的消息），
# 因此复制消息时只拷 role/content/created_at，让新库重新分配 id，彻底避开自增冲突。

def create_branch_conversation(source_conv_id, branch_msg_id):
    """从 source 对话的第 branch_msg_id 条消息处分叉，创建一个兄弟对话。

    - 复制 branch_msg_id 及之前的所有消息到新对话（只拷 role/content/created_at，
      新库重新分配 id，避免自增冲突）。
    - 新对话 parent_conv_id 指向 source，branch_label 自动编号（分支1/分支2...）。
    - 返回新对话 id；源对话不存在时返回 None。
    """
    with get_db_context() as conn:
        cur = conn.cursor()
        # 读源对话元信息
        cur.execute(
            "SELECT name, agent_avatar, system_prompt, code_interpreter "
            "FROM conversations WHERE id=?",
            (source_conv_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        name, avatar, prompt, code_interp = row

        # 计算分支序号：已有子分支数量 + 1
        child_cnt = cur.execute(
            "SELECT COUNT(*) FROM conversations WHERE parent_conv_id=?",
            (source_conv_id,),
        ).fetchone()[0]
        branch_index = child_cnt + 1
        branch_label = f"分支{branch_index}"
        new_name = f"{name} · {branch_label}"

        # 先找空位（此刻新对话尚未入库，不会与自己冲突）
        col, row_ = find_empty_grid_slot(conn)

        new_id_ = new_id()
        now = now_str()
        cur.execute(
            """INSERT INTO conversations
               (id, name, agent_avatar, system_prompt, card_col, card_row,
                card_width, card_height, code_interpreter, parent_conv_id,
                branch_label, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (new_id_, new_name, avatar or "default.png", prompt or "",
             col, row_, 1, 1, int(code_interp or 0), source_conv_id, branch_label,
             now, now),
        )

        # 复制消息：只拷 role/content/created_at，让新库自增分配 id
        cur.execute(
            "SELECT role, content, created_at FROM messages "
            "WHERE conversation_id=? AND id <= ? ORDER BY id ASC",
            (source_conv_id, branch_msg_id),
        )
        msgs = cur.fetchall()
        for (role, content, created_at) in msgs:
            cur.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) "
                "VALUES (?, ?, ?, ?)",
                (new_id_, role, content, created_at),
            )
        conn.commit()
    return new_id_


def get_conversation_branch_info(conv_id):
    """返回 (parent_conv_id, branch_label, name)；对话不存在返回 None。"""
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT parent_conv_id, branch_label, name FROM conversations WHERE id=?",
            (conv_id,),
        ).fetchone()
    if not row:
        return None
    return (row[0], row[1], row[2])


def get_branch_children(conv_id):
    """返回某对话的直接子分支列表 [(id, name, branch_label), ...]，按 branch_label 排序。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, name, branch_label FROM conversations "
            "WHERE parent_conv_id=? ORDER BY branch_label",
            (conv_id,),
        ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def get_branch_root(conv_id):
    """沿 parent_conv_id 向上回溯，返回家族树的根对话 id。"""
    current = conv_id
    with get_db_context() as conn:
        while True:
            row = conn.execute(
                "SELECT parent_conv_id FROM conversations WHERE id=?",
                (current,),
            ).fetchone()
            if not row or row[0] is None:
                return current
            current = row[0]


def get_all_conversations_tree():
    """返回全部普通对话的 (id, name, parent_conv_id, branch_label)，用于前端构建分支树。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_conv_id, branch_label FROM conversations "
            "WHERE id != '__assistant__' ORDER BY created_at"
        ).fetchall()
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def export_conversation_markdown(conversation_id, output_path):
    """把单个对话导出为 Markdown 文件。

    包含对话名称、导出时间，以及按时间正序的所有消息（用户 / AI 分节）。
    返回 True 成功，False 失败（对话不存在或写文件失败）。
    """
    try:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM conversations WHERE id=?", (conversation_id,))
            row = cursor.fetchone()
            if not row:
                return False
            name = row[0] or "对话"
            cursor.execute(
                "SELECT role, content, created_at FROM messages "
                "WHERE conversation_id=? ORDER BY id ASC",
                (conversation_id,),
            )
            msgs = cursor.fetchall()

        lines = [f"# {name}", "",
                 f"> 导出时间：{now_str()}", ""]
        for role, content, created_at in msgs:
            who = "用户" if role == "user" else "AI"
            lines.append(f"## {who}（{created_at}）")
            lines.append("")
            lines.append(content or "")
            lines.append("")
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return True
    except Exception:
        return False


def get_all_conversation_ids():
    """返回全部（非助手）对话的 id 列表，按 card_row / card_col 排序，供「导出全部」使用"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id FROM conversations WHERE id != '__assistant__' "
            "ORDER BY card_row, card_col"
        ).fetchall()
    return [r[0] for r in rows]


# === 助手记忆摘要（assistant_memory 表）===
# 这张表是「全局」的：不区分对话 / 助手，只存「关于这个用户，助手已知的信息」摘要。
# 由 chat_component._generate_memory 在长对话后自动写入，也允许用户在前端手动增删改。

def get_all_memories():
    """返回全部记忆 (id, summary, created_at)，按 id 倒序（最新在前）"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, summary, created_at FROM assistant_memory ORDER BY id DESC"
        ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]


def add_memory(summary):
    """新增一条记忆，返回新记录 id；summary 为空返回 None"""
    summary = (summary or "").strip()
    if not summary:
        return None
    with get_db_context() as conn:
        cur = conn.execute(
            "INSERT INTO assistant_memory (summary, created_at) VALUES (?, ?)",
            (summary, now_str()),
        )
        conn.commit()
        return cur.lastrowid


def update_memory(mid, summary):
    """更新某条记忆的摘要；summary 为空返回 False"""
    summary = (summary or "").strip()
    if not summary:
        return False
    with get_db_context() as conn:
        conn.execute(
            "UPDATE assistant_memory SET summary=? WHERE id=?", (summary, mid)
        )
        conn.commit()
    return True


def delete_memory(mid):
    """删除某条记忆"""
    with get_db_context() as conn:
        conn.execute("DELETE FROM assistant_memory WHERE id=?", (mid,))
        conn.commit()


def prune_memories(max_keep=50):
    """保留最近 max_keep 条记忆，删除更旧的（按 id 升序删多余的），防止 assistant_memory 无限增长。"""
    with get_db_context() as conn:
        total = conn.execute("SELECT COUNT(*) FROM assistant_memory").fetchone()[0]
        if total > max_keep:
            excess = total - max_keep
            conn.execute(
                "DELETE FROM assistant_memory WHERE id IN "
                "(SELECT id FROM assistant_memory ORDER BY id ASC LIMIT ?)",
                (excess,),
            )
            conn.commit()

# === 本地知识库（RAG）===
# knowledge_bases：一个知识库（可含多个文件）；kb_chunks：被切分的文本片段。
# 由 rag.py 负责抽文本 / 切分 / 检索，这里只收口数据库读写。

def create_knowledge_base(name):
    """新建一个知识库，返回其 id；name 为空时回退为「知识库」"""
    kb_id = new_id()
    name = (name or "").strip() or "知识库"
    now = now_str()
    with get_db_context() as conn:
        conn.execute(
            "INSERT INTO knowledge_bases (id, name, created_at) VALUES (?, ?, ?)",
            (kb_id, name, now),
        )
        conn.commit()
    return kb_id

def rename_knowledge_base(kb_id, name):
    """重命名知识库（name 为空不改动）"""
    name = (name or "").strip()
    if not name:
        return
    with get_db_context() as conn:
        conn.execute(
            "UPDATE knowledge_bases SET name=? WHERE id=?",
            (name, kb_id),
        )
        conn.commit()

def delete_knowledge_base(kb_id):
    """删除知识库（依赖 ON DELETE CASCADE 连带删除其全部分块）"""
    with get_db_context() as conn:
        conn.execute("DELETE FROM knowledge_bases WHERE id=?", (kb_id,))
        conn.commit()

def list_knowledge_bases():
    """返回全部知识库 (id, name, created_at)，按创建时间倒序（最新在前）"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at FROM knowledge_bases "
            "ORDER BY created_at DESC"
        ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]

def get_knowledge_base(kb_id):
    """返回单个知识库 (id, name, created_at)，不存在返回 None"""
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id, name, created_at FROM knowledge_bases WHERE id=?",
            (kb_id,),
        ).fetchone()
    return (row[0], row[1], row[2]) if row else None

def get_kb_chunk_count(kb_id):
    """返回某知识库的分块总数"""
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM kb_chunks WHERE kb_id=?", (kb_id,)
        ).fetchone()
    return row[0] if row else 0

def add_kb_chunks(kb_id, chunks):
    """批量写入分块。chunks 为列表，每项是 (content, source, meta_dict, embedding_bytes)。
    embedding_bytes 为可选第 4 元素（bytes），缺省为 None 表示仅文本、未做语义向量化。

    注意：调用方 ingest_file 会在入库时把每个分块的向量算好一起写入；同来源覆盖更新时
    先删旧分块（delete_kb_chunks_for_source）再调用本函数，因此向量不会残留旧值。
    """
    if not chunks:
        return
    rows = [
        (kb_id, c[0], c[1] if len(c) > 1 else "",
         json.dumps(c[2], ensure_ascii=False) if len(c) > 2 and c[2] else "{}",
         c[3] if len(c) > 3 else None)
        for c in chunks
    ]
    with get_db_context() as conn:
        conn.executemany(
            "INSERT INTO kb_chunks (kb_id, content, source, meta_json, embedding) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()

def delete_kb_chunks_for_source(kb_id, source):
    """删除某知识库中来自同一文件的全部分块（再上传同名文件时先清旧数据）"""
    with get_db_context() as conn:
        conn.execute(
            "DELETE FROM kb_chunks WHERE kb_id=? AND source=?",
            (kb_id, source),
        )
        conn.commit()

def list_kb_sources(kb_id):
    """返回某知识库的文件来源列表：每项 (source, chunk_count, total_chars)，
    按分块数倒序。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT source, COUNT(*), COALESCE(SUM(LENGTH(content)), 0) "
            "FROM kb_chunks WHERE kb_id=? GROUP BY source",
            (kb_id,),
        ).fetchall()
    return [(r[0], r[1], r[2]) for r in rows]

def get_kb_chunks(kb_id):
    """返回某知识库的全部分块 (content, source)，供 BM25 检索在内存中打分。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT content, source FROM kb_chunks WHERE kb_id=?", (kb_id,)
        ).fetchall()
    return [(r[0], r[1]) for r in rows]


def get_kb_chunks_with_embedding(kb_id):
    """返回某知识库全部分块 (content, source, meta_dict, embedding_bytes)，供混合检索。
    embedding_bytes 可能为 None（旧数据未做向量化），调用方据此退回纯 BM25。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT content, source, meta_json, embedding FROM kb_chunks WHERE kb_id=?",
            (kb_id,),
        ).fetchall()
    out = []
    for r in rows:
        meta = {}
        try:
            meta = json.loads(r[2]) if r[2] else {}
        except Exception:
            meta = {}
        out.append((r[0], r[1], meta, r[3]))
    return out

# === 对话 ↔ 知识库 多对多（一个对话可勾选多个知识库）===
def get_conversation_kbs(conv_id):
    """返回某对话勾选的知识库 id 列表（按写入顺序）。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT kb_id FROM conversation_kbs WHERE conv_id=? ORDER BY rowid",
            (conv_id,),
        ).fetchall()
    return [r[0] for r in rows]

def set_conversation_kbs(conv_id, kb_ids):
    """覆盖写入某对话勾选的知识库集合（kb_ids 为列表 / 集合 / 元组）。

    内部按出现顺序去重保序；空集合则清空该对话的全部勾选。
    """
    # 去重保序
    seen = set()
    ordered = []
    for k in (kb_ids or []):
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    with get_db_context() as conn:
        conn.execute("DELETE FROM conversation_kbs WHERE conv_id=?", (conv_id,))
        for kid in ordered:
            conn.execute(
                "INSERT OR IGNORE INTO conversation_kbs (conv_id, kb_id) VALUES (?, ?)",
                (conv_id, kid),
            )
        conn.commit()


# === 节点式工作流画布（workflows 表）===
# 一张工作流 = 一组节点卡片（cards_json）+ 一组连线（connections_json）。
# 节点字段：id / name / prompt(系统提示词) / left / top（画布坐标，引擎不读，仅画布用）。
# 连线字段：from(源节点 id) / to(目标节点 id) / condition(条件文字，空=无条件)。
# 引擎 workflow_engine 既用 connections 做路由，也用每个卡片的 sources 拼输入，
# 因此 save_workflow 时由 connections 反推每张卡片的 sources，保证两者一致。

def list_workflows():
    """返回全部工作流 (id, name, created_at, updated_at)，按更新时间倒序。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at, updated_at FROM workflows "
            "ORDER BY updated_at DESC"
        ).fetchall()
    return [(r[0], r[1], r[2], r[3]) for r in rows]


def create_workflow(name):
    """新建一个空工作流，返回其 id；name 为空回退为「新工作流」。"""
    wf_id = new_id()
    name = (name or "").strip() or "新工作流"
    now = now_str()
    with get_db_context() as conn:
        conn.execute(
            "INSERT INTO workflows (id, name, cards_json, connections_json, "
            "created_at, updated_at) VALUES (?, ?, '[]', '[]', ?, ?)",
            (wf_id, name, now, now),
        )
        conn.commit()
    return wf_id


def rename_workflow(wf_id, name):
    """重命名工作流（name 为空不改动）。"""
    name = (name or "").strip()
    if not name:
        return
    with get_db_context() as conn:
        conn.execute(
            "UPDATE workflows SET name=?, updated_at=? WHERE id=?",
            (name, now_str(), wf_id),
        )
        conn.commit()


def delete_workflow(wf_id):
    """删除工作流（含其 cards / connections）。"""
    with get_db_context() as conn:
        conn.execute("DELETE FROM workflows WHERE id=?", (wf_id,))
        conn.commit()


def get_workflow(wf_id):
    """返回单个工作流 (id, name, cards_json, connections_json, created_at, updated_at)，
    不存在返回 None。"""
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id, name, cards_json, connections_json, created_at, updated_at "
            "FROM workflows WHERE id=?",
            (wf_id,)
        ).fetchone()
    if not row:
        return None
    return (row[0], row[1], row[2], row[3], row[4], row[5])


def save_workflow(wf_id, name, cards, connections):
    """保存工作流：写入名称、卡片、连线，并刷新 updated_at。

    cards / connections 是 Python 列表（节点 dict 可含 left/top 画布坐标）。
    写入前由 connections 反推每张卡片的 sources（来源节点列表），与引擎保持一致。
    """
    import json as _json

    # 由连线反推 sources：sources[X] = [所有 from，其中 to==X]
    src_map = {}
    for conn in connections:
        f = conn.get("from", "")
        t = conn.get("to", "")
        if f and t:
            src_map.setdefault(t, [])
            if f not in src_map[t]:
                src_map[t].append(f)
    for c in cards:
        c["sources"] = src_map.get(c["id"], [])

    cards_json = _json.dumps(cards, ensure_ascii=False)
    connections_json = _json.dumps(connections, ensure_ascii=False)
    with get_db_context() as conn:
        conn.execute(
            "UPDATE workflows SET name=?, cards_json=?, connections_json=?, "
            "updated_at=? WHERE id=?",
            (name, cards_json, connections_json, now_str(), wf_id),
        )
        conn.commit()
