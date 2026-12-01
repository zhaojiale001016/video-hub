"""sqlite 队列与状态机。

状态流转:
  new --(下载成功+元数据生成)--> ready --(投稿成功)--> published
   |                          +-> downloaded (下载成功但元数据待生成)
   +--(下载/投稿失败)--> failed  --(retry)--> new / ready
  任意 --(人工跳过)--> skipped
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  source_name   TEXT NOT NULL,
  line          TEXT NOT NULL,
  platform      TEXT DEFAULT '',
  source_id     TEXT NOT NULL,
  source_url    TEXT DEFAULT '',
  orig_title    TEXT DEFAULT '',
  orig_desc     TEXT DEFAULT '',
  uploader      TEXT DEFAULT '',
  duration      REAL DEFAULT 0,
  upload_date   TEXT DEFAULT '',
  status        TEXT DEFAULT 'new',
  fail_reason   TEXT DEFAULT '',
  file_path     TEXT DEFAULT '',
  cover_path    TEXT DEFAULT '',
  subtitle_path TEXT DEFAULT '',
  downloaded_at INTEGER DEFAULT 0,
  title         TEXT DEFAULT '',
  description   TEXT DEFAULT '',
  tags          TEXT DEFAULT '[]',
  tid           INTEGER DEFAULT 0,
  mission_id    INTEGER DEFAULT 0,
  dtime         INTEGER DEFAULT 0,
  bvid          TEXT DEFAULT '',
  pub_log       TEXT DEFAULT '',
  created_at    INTEGER,
  updated_at    INTEGER,
  published_at  INTEGER,
  UNIQUE(platform, source_id)
);
CREATE INDEX IF NOT EXISTS idx_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_line   ON items(line);
"""

# 版本化迁移: 下标+1 = 版本号, 按 PRAGMA user_version 只补跑没跑过的。
# 只追加不改旧条目; 版本 1 之前的列靠 __init__ 里的幂等补列(历史包袱)。
MIGRATIONS = [
    # v1: 下载临时性失败重试计数 + B站播放数据回流
    """ALTER TABLE items ADD COLUMN retries INTEGER DEFAULT 0;
       ALTER TABLE items ADD COLUMN stats TEXT DEFAULT '';""",
    # v2: 投递尝试历史(每平台每次一行; extra_pub 只存最新结论)
    """CREATE TABLE IF NOT EXISTS pub_attempts (
         id INTEGER PRIMARY KEY AUTOINCREMENT,
         item_id INTEGER NOT NULL, platform TEXT NOT NULL,
         ok INTEGER, msg TEXT DEFAULT '', cover INTEGER, ts INTEGER);
       CREATE INDEX IF NOT EXISTS idx_attempt_item ON pub_attempts(item_id);""",
    # v3: 封面钩子字入库——此前只压在图上没存, 抽屉重开主/副标题输入框无法回显
    """ALTER TABLE items ADD COLUMN cover_text TEXT DEFAULT '';""",
    # v4: 条目级字幕策略覆盖——本地原创稿导入时可单独指定(不加/强制转写), 优先于源与内容线
    """ALTER TABLE items ADD COLUMN sub_policy TEXT DEFAULT '';""",
    # v5: 条目级配音策略覆盖——''跟随内容线 / on 强制配音 / off 不配音
    """ALTER TABLE items ADD COLUMN dub_policy TEXT DEFAULT '';""",
]


def _now() -> int:
    return int(time.time())


class DB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.executescript(SCHEMA)
            # 老库缺列时补列
            cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(items)")}
            for col, ddl in (("mission_id", "ALTER TABLE items ADD COLUMN mission_id INTEGER DEFAULT 0"),
                             ("dtime", "ALTER TABLE items ADD COLUMN dtime INTEGER DEFAULT 0"),
                             ("downloaded_at", "ALTER TABLE items ADD COLUMN downloaded_at INTEGER DEFAULT 0"),
                             ("verified_at", "ALTER TABLE items ADD COLUMN verified_at INTEGER DEFAULT 0"),
                             ("extra_pub", "ALTER TABLE items ADD COLUMN extra_pub TEXT DEFAULT ''"),
                             ("pub_platforms", "ALTER TABLE items ADD COLUMN pub_platforms TEXT DEFAULT ''"),
                             ("copyright", "ALTER TABLE items ADD COLUMN copyright INTEGER DEFAULT 0"),
                             ("cover_portrait_path", "ALTER TABLE items ADD COLUMN cover_portrait_path TEXT DEFAULT ''")):
                if col not in cols:
                    self.conn.execute(ddl)
            self.conn.commit()
            ver = self.conn.execute("PRAGMA user_version").fetchone()[0]
            for n, script in enumerate(MIGRATIONS, 1):
                if n > ver:
                    self.conn.executescript(script)
                    self.conn.execute(f"PRAGMA user_version={n}")
                    self.conn.commit()

    def insert_item(self, item: dict) -> int | None:
        """插入新条目，已存在(同 platform+source_id)返回 None。"""
        now = _now()
        with self._lock:
            cur = self.conn.execute(
            """INSERT OR IGNORE INTO items
               (source_name, line, platform, source_id, source_url, orig_title,
                orig_desc, uploader, duration, upload_date, status, tid, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?, 'new', ?, ?, ?)""",
            (
                item.get("source_name", ""), item.get("line", ""),
                item.get("platform", ""), item["source_id"],
                item.get("source_url", ""), item.get("orig_title", ""),
                item.get("orig_desc", ""), item.get("uploader", ""),
                item.get("duration") or 0, item.get("upload_date", ""),
                item.get("tid") or 0, now, now,
            ),
        )
            self.conn.commit()
            return cur.lastrowid if cur.rowcount else None

    def get(self, item_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def find_source(self, platform: str, source_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM items WHERE platform=? AND source_id=?",
                                (platform, source_id)).fetchone()
        return dict(row) if row else None

    def list_items(self, status: str | None = None, line: str | None = None,
                   limit: int = 200, offset: int = 0, q: str | None = None,
                   origin: str | None = None) -> list[dict]:
        """q: 标题/原标题/UP主/bvid 子串搜索(全库, 不受分页已加载范围限制)。
        origin: local=本地导入(原创线) | feed=订阅源(搬运线) | None=全部。"""
        sql, args = self._filter(status, line, q, origin)
        sql = "SELECT * FROM items" + sql + " ORDER BY id DESC LIMIT ? OFFSET ?"
        return [dict(r) for r in self.conn.execute(sql, [*args, limit, offset]).fetchall()]

    def count_items(self, status: str | None = None, line: str | None = None,
                    q: str | None = None, origin: str | None = None) -> int:
        sql, args = self._filter(status, line, q, origin)
        return self.conn.execute("SELECT COUNT(*) c FROM items" + sql, args).fetchone()["c"]

    @staticmethod
    def _filter(status, line, q, origin=None) -> tuple[str, list]:
        sql, args = " WHERE 1=1", []
        if origin == "local":
            sql += " AND platform='local'"
        elif origin == "feed":
            sql += " AND platform!='local'"
        if status:                              # 支持 "a,b" 多状态合并查询
            sts = status.split(",")
            sql += f" AND status IN ({','.join('?' * len(sts))})"
            args += sts
        if line:
            sql += " AND line=?"
            args.append(line)
        kw = (q or "").strip()
        if kw:
            like = "%" + kw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (" AND (title LIKE ? ESCAPE '\\' OR orig_title LIKE ? ESCAPE '\\'"
                    " OR uploader LIKE ? ESCAPE '\\' OR bvid LIKE ? ESCAPE '\\')")
            args += [like] * 4
        return sql, args

    def add_attempt(self, item_id: int, platform: str, ok, msg: str = "", cover=None):
        """记一次平台投递尝试(成功/失败都记), 供事后追溯与统计。"""
        with self._lock:
            self.conn.execute(
                "INSERT INTO pub_attempts (item_id, platform, ok, msg, cover, ts) VALUES (?,?,?,?,?,?)",
                (item_id, platform, None if ok is None else int(bool(ok)), (msg or "")[:300],
                 None if cover is None else int(bool(cover)), _now()))
            self.conn.commit()

    def attempts(self, item_id: int, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT platform, ok, msg, cover, ts FROM pub_attempts WHERE item_id=? "
            "ORDER BY id DESC LIMIT ?", (item_id, limit)).fetchall()]

    def backup(self, dst: str):
        """在线一致性快照(sqlite backup API)——直接拷文件可能拷到写了一半的页。"""
        with self._lock:
            out = sqlite3.connect(dst)
            try:
                self.conn.backup(out)
            finally:
                out.close()

    def update(self, item_id: int, **fields):
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))
            self.conn.commit()

    def delete(self, item_id: int):
        """删条目(仅用于入库后立刻失败的回滚; 正常流转走 skipped 保留去重记录)。"""
        with self._lock:
            self.conn.execute("DELETE FROM items WHERE id=?", (item_id,))
            self.conn.commit()

    def set_status(self, item_id: int, status: str, fail_reason: str = ""):
        self.update(item_id, status=status, fail_reason=fail_reason)

    def set_meta(self, item_id: int, title: str, desc: str, tags: list, tid: int):
        self.update(item_id, title=title, description=desc,
                    tags=json.dumps(tags, ensure_ascii=False), tid=tid)

    def unskip(self, item_id: int):
        """撤销跳过: 回 new 状态等待重新处理。"""
        self.update(item_id, status="new", fail_reason="")

    def published_unverified(self, max_age: int = 86400) -> list[dict]:
        """已发布且超过 max_age 未复核的条目(用于审核回执巡检)。"""
        cut = _now() - max_age
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM items WHERE status='published' AND bvid!='' AND verified_at < ?",
            (cut,)).fetchall()]

    def mark_verified(self, item_id: int, fail_reason: str = ""):
        self.update(item_id, verified_at=_now(), fail_reason=fail_reason)

    def mark_published(self, item_id: int, bvid: str, log: str = ""):
        self.update(item_id, status="published", bvid=bvid,
                    pub_log=log, published_at=_now(), fail_reason="")

    def counts(self) -> dict:
        rows = self.conn.execute(
            "SELECT status, COUNT(*) c FROM items GROUP BY status").fetchall()
        return {r["status"]: r["c"] for r in rows}

    def platform_pub_counts(self) -> dict:
        """每平台投递成败数: {platform: [ok_count, fail_count]}。
        B站以 bvid 为准, 其余平台扫 extra_pub JSON。"""
        rows = self.conn.execute(
            "SELECT bvid, extra_pub FROM items "
            "WHERE bvid!='' OR extra_pub!=''").fetchall()
        out: dict[str, list[int]] = {}
        for r in rows:
            if r["bvid"]:
                out.setdefault("bilibili", [0, 0])[0] += 1
            try:
                res = json.loads(r["extra_pub"] or "{}")
            except Exception:
                continue
            for p, v in res.items():
                if not isinstance(v, dict):
                    continue
                if p == "bilibili" and r["bvid"]:
                    continue            # bvid 已计成功, extra_pub 同腿不重复计
                if v.get("ok") is None:
                    continue            # "未勾选"哨兵不计成败
                slot = out.setdefault(p, [0, 0])
                slot[0 if v.get("ok") else 1] += 1
        return out

    def published_today(self) -> int:
        start = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
        return self.conn.execute(
            "SELECT COUNT(*) c FROM items WHERE published_at >= ?", (start,)
        ).fetchone()["c"]

    def downloaded_today(self) -> int:
        """今日完成下载的条数，用于每日下载额度。"""
        start = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
        return self.conn.execute(
            "SELECT COUNT(*) c FROM items WHERE downloaded_at >= ?", (start,)
        ).fetchone()["c"]
