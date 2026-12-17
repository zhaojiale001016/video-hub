"""sqlite 队列与状态机。

状态流转:
  new --(下载成功+元数据生成)--> ready --(投稿成功)--> published
   |                          +-> downloaded (下载成功但元数据待生成)
   +--(下载/投稿失败)--> failed  --(retry)--> new / ready
  任意 --(人工跳过)--> skipped
"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path


def _today_start() -> int:
    return int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))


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
    # v6: 内容资产库/AI剪辑/运营闭环底座——媒体信息+QA+分平台文案+剪辑子资产+指标快照+全文索引
    """ALTER TABLE items ADD COLUMN media_info TEXT DEFAULT '';
       ALTER TABLE items ADD COLUMN qa_report TEXT DEFAULT '';
       ALTER TABLE items ADD COLUMN platform_meta TEXT DEFAULT '';
       ALTER TABLE items ADD COLUMN subtitle_text TEXT DEFAULT '';
       CREATE TABLE IF NOT EXISTS clips (
         id INTEGER PRIMARY KEY AUTOINCREMENT,
         parent_id INTEGER NOT NULL,
         title TEXT DEFAULT '', start_sec REAL DEFAULT 0, end_sec REAL DEFAULT 0,
         aspect TEXT DEFAULT '9:16', status TEXT DEFAULT 'rendered',
         file_path TEXT DEFAULT '', cover_path TEXT DEFAULT '',
         plan_json TEXT DEFAULT '', qa_json TEXT DEFAULT '',
         created_at INTEGER, updated_at INTEGER);
       CREATE INDEX IF NOT EXISTS idx_clips_parent ON clips(parent_id);
       CREATE TABLE IF NOT EXISTS post_metrics (
         id INTEGER PRIMARY KEY AUTOINCREMENT,
         item_id INTEGER NOT NULL, platform TEXT NOT NULL,
         metrics TEXT DEFAULT '{}', ts INTEGER);
       CREATE INDEX IF NOT EXISTS idx_metrics_item ON post_metrics(item_id, platform, ts);
       CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
         title, orig_title, description, tags, uploader, subtitle_text,
         item_id UNINDEXED, tokenize='trigram');""",
    # v7: 发现期播放量——下载挑选的质量信号(NULL=未捕获/太新无数据, 与0次播放区分)
    """ALTER TABLE items ADD COLUMN view_count INTEGER DEFAULT NULL;""",
    # v8: 私人片库——剧/季/集分组 + 条目级可见性(''=公开 / private=仅自己可见)
    """CREATE TABLE IF NOT EXISTS series (
         id INTEGER PRIMARY KEY AUTOINCREMENT,
         title TEXT NOT NULL, orig_title TEXT DEFAULT '', kind TEXT DEFAULT 'tv',
         year TEXT DEFAULT '', glossary TEXT DEFAULT '', collection TEXT DEFAULT '',
         note TEXT DEFAULT '', created_at INTEGER, updated_at INTEGER);
       ALTER TABLE items ADD COLUMN series_id INTEGER DEFAULT 0;
       ALTER TABLE items ADD COLUMN season INTEGER DEFAULT 0;
       ALTER TABLE items ADD COLUMN episode INTEGER DEFAULT 0;
       ALTER TABLE items ADD COLUMN visibility TEXT DEFAULT '';
       CREATE INDEX IF NOT EXISTS idx_items_series ON items(series_id);""",
    # v9: 剧集级 B站分区(分集入库时继承; 0=默认分区)
    """ALTER TABLE series ADD COLUMN tid INTEGER DEFAULT 0;""",
    # v10: 烧录前校对字幕——0 不停 / 1 字幕出来后停在烧录前等人工确认 / 2 已确认
    """ALTER TABLE items ADD COLUMN sub_hold INTEGER DEFAULT 0;""",
    # v11: 剧集资料(海报/来源) + 追更(开关/检索词/限定季/已尝试记录/上次检查时间)
    """ALTER TABLE series ADD COLUMN poster_path TEXT DEFAULT '';
       ALTER TABLE series ADD COLUMN meta_src TEXT DEFAULT '';
       ALTER TABLE series ADD COLUMN follow INTEGER DEFAULT 0;
       ALTER TABLE series ADD COLUMN follow_q TEXT DEFAULT '';
       ALTER TABLE series ADD COLUMN follow_season INTEGER DEFAULT 0;
       ALTER TABLE series ADD COLUMN follow_seen TEXT DEFAULT '';
       ALTER TABLE series ADD COLUMN followed_at INTEGER DEFAULT 0;""",
    # v12: 是否占每日下载额度——手动点名/片库处理可强制下载但不消耗自动批量额度;
    # 老库无法追溯来源, 默认 1 保持保守口径
    """ALTER TABLE items ADD COLUMN download_quota INTEGER DEFAULT 1;""",
]


def _now() -> int:
    return int(time.time())


class _Rows:
    """已取尽的查询结果, 接口同游标的读取子集。"""
    __slots__ = ("_rows", "_i")

    def __init__(self, rows: list):
        self._rows, self._i = rows, 0

    def fetchone(self):
        if self._i >= len(self._rows):
            return None
        self._i += 1
        return self._rows[self._i - 1]

    def fetchall(self) -> list:
        rest, self._i = self._rows[self._i:], len(self._rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


class _Conn:
    """串行化的共享连接: 所有语句持锁执行, 查询在锁内取尽再返回。

    多线程共用一条 sqlite 连接时, 相同 SQL 命中语句缓存会互相重置游标——
    读到 None/空集/API misuse。锁必须罩住 execute+fetch 整段, 只锁写不够。"""

    def __init__(self, raw: sqlite3.Connection, lock):
        self._raw, self._lock = raw, lock

    def execute(self, sql: str, args=()):
        with self._lock:
            cur = self._raw.execute(sql, args)
            return _Rows(cur.fetchall()) if cur.description else cur

    def executescript(self, script: str):
        with self._lock:
            return self._raw.executescript(script)

    def commit(self):
        with self._lock:
            self._raw.commit()

    def backup(self, target: sqlite3.Connection):
        with self._lock:
            self._raw.backup(target)

    def close(self):
        with self._lock:
            self._raw.close()


class DB:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        raw = sqlite3.connect(path, check_same_thread=False, timeout=30)
        raw.row_factory = sqlite3.Row
        self.conn = _Conn(raw, self._lock)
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
                orig_desc, uploader, duration, upload_date, status, tid, view_count, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?, 'new', ?, ?, ?, ?)""",
            (
                item.get("source_name", ""), item.get("line", ""),
                item.get("platform", ""), item["source_id"],
                item.get("source_url", ""), item.get("orig_title", ""),
                item.get("orig_desc", ""), item.get("uploader", ""),
                item.get("duration") or 0, item.get("upload_date", ""),
                item.get("tid") or 0, item.get("view_count"), now, now,
            ),
        )
            self.conn.commit()
            return cur.lastrowid if cur.rowcount else None

    def get(self, item_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def touch_view_count(self, platform: str, source_id: str, vc: int) -> None:
        """轮询再遇时回填/刷新播放量: NULL→有值, 或单调递增才更新(只涨不跌)。"""
        with self._lock:
            self.conn.execute(
                """UPDATE items SET view_count=?
                   WHERE platform=? AND source_id=?
                     AND (view_count IS NULL OR view_count < ?)""",
                (vc, platform, source_id, vc))
            self.conn.commit()

    def find_source(self, platform: str, source_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM items WHERE platform=? AND source_id=?",
                                (platform, source_id)).fetchone()
        return dict(row) if row else None

    def dup_title_exists(self, uploader: str, title: str) -> bool:
        """同人同标题条目已存在(任何状态)即视为重复内容。集锦/连载频道常给
        不同视频重用一字不差的标题, 视频号不同导致唯一键拦不住——对用户就是重复。
        只在轮询入库前用; 空人名/空标题不参与(误伤面太大), 手动导入不受此限。"""
        u, t = (uploader or "").strip().lower(), (title or "").strip().lower()
        if not u or not t:
            return False
        row = self.conn.execute(
            """SELECT 1 FROM items WHERE uploader != ''
               AND lower(trim(uploader))=? AND lower(trim(orig_title))=? LIMIT 1""",
            (u, t)).fetchone()
        return row is not None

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

    def items_with_file_paths(self, status: str | None = None, line: str | None = None,
                              origin: str | None = None, limit: int = 5000) -> list[dict]:
        """有 file_path 的资产候选。是否真实存在由上层 Path 判断——DB 里可能有历史悬空路径。"""
        sql, args = self._filter(status, line, None, origin)
        sql += " AND file_path != ''"
        sql = "SELECT * FROM items" + sql + " ORDER BY id DESC LIMIT ?"
        return [dict(r) for r in self.conn.execute(sql, [*args, limit]).fetchall()]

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


    # ── v3 内容资产/剪辑/运营数据 ──
    def insert_clip(self, parent_id: int, **fields) -> int:
        now = _now()
        cols = {"parent_id": parent_id, "title": "", "start_sec": 0, "end_sec": 0,
                "aspect": "9:16", "status": "rendered", "file_path": "", "cover_path": "",
                "plan_json": "", "qa_json": "", **fields}
        keys = list(cols)
        with self._lock:
            cur = self.conn.execute(
                f"INSERT INTO clips ({','.join(keys)},created_at,updated_at) "
                f"VALUES ({','.join('?' * len(keys))},?,?)",
                (*[cols[k] for k in keys], now, now))
            self.conn.commit()
            return cur.lastrowid

    def update_clip(self, clip_id: int, **fields):
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE clips SET {cols} WHERE id=?", (*fields.values(), clip_id))
            self.conn.commit()

    def get_clip(self, clip_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        return dict(row) if row else None

    def clips_for_item(self, item_id: int, limit: int = 100) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM clips WHERE parent_id=? ORDER BY id DESC LIMIT ?",
            (item_id, limit)).fetchall()]

    def add_metric(self, item_id: int, platform: str, metrics: dict, ts: int | None = None):
        """发布效果快照。只存纯数字/字符串字典, 历史保留用于趋势。"""
        clean = {str(k): v for k, v in (metrics or {}).items()
                 if isinstance(v, (int, float, str)) and k != "t"}
        if not clean:
            return
        with self._lock:
            self.conn.execute(
                "INSERT INTO post_metrics (item_id, platform, metrics, ts) VALUES (?,?,?,?)",
                (item_id, platform, json.dumps(clean, ensure_ascii=False), ts or _now()))
            self.conn.commit()

    def metrics_for_item(self, item_id: int, limit: int = 100) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM post_metrics WHERE item_id=? ORDER BY ts DESC, id DESC LIMIT ?",
            (item_id, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try: d["metrics"] = json.loads(d.get("metrics") or "{}")
            except Exception: d["metrics"] = {}
            out.append(d)
        return out

    def latest_metrics(self, limit: int = 1000) -> list[dict]:
        """每 item+platform 最新一条快照, 供运营聚合。"""
        rows = self.conn.execute(
            """SELECT m.* FROM post_metrics m
               JOIN (SELECT item_id, platform, MAX(ts) mt FROM post_metrics
                     GROUP BY item_id, platform) x
                 ON x.item_id=m.item_id AND x.platform=m.platform AND x.mt=m.ts
               ORDER BY m.ts DESC LIMIT ?""", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try: d["metrics"] = json.loads(d.get("metrics") or "{}")
            except Exception: d["metrics"] = {}
            out.append(d)
        return out

    def reindex_item(self, item: dict, subtitle_text: str = ""):
        """重建单条全文索引。trigram 对中文子串比默认 unicode61 更适合。"""
        def _tags(v):
            if isinstance(v, list): return " ".join(map(str, v))
            try: return " ".join(map(str, json.loads(v or "[]")))
            except Exception: return str(v or "")
        with self._lock:
            self.conn.execute("DELETE FROM items_fts WHERE item_id=?", (item["id"],))
            self.conn.execute(
                "INSERT INTO items_fts (item_id,title,orig_title,description,tags,uploader,subtitle_text)"
                " VALUES (?,?,?,?,?,?,?)",
                (item["id"], item.get("title") or "", item.get("orig_title") or "",
                 (item.get("description") or item.get("orig_desc") or ""), _tags(item.get("tags")),
                 item.get("uploader") or "", subtitle_text or ""))
            self.conn.execute("UPDATE items SET subtitle_text=? WHERE id=?", (subtitle_text or "", item["id"]))
            self.conn.commit()

    @staticmethod
    def _fts_match(q: str) -> str:
        # 词组用 OR 连接; 双引号转义, 防 MATCH 语法注入。空则永远不匹配。
        parts = [x for x in re.split(r"\s+", (q or "").strip()) if x]
        if not parts:
            return '""'
        return " OR ".join('"' + x.replace('"', '""') + '"' for x in parts[:8])

    def search_item_ids(self, q: str, limit: int = 200) -> list[int]:
        """全文索引搜 item id; 索引空/查询太短/FTS异常时回退 LIKE。"""
        kw = (q or "").strip()
        if not kw:
            return []
        ids: list[int] = []
        try:
            rows = self.conn.execute(
                "SELECT item_id FROM items_fts WHERE items_fts MATCH ? LIMIT ?",
                (self._fts_match(kw), limit)).fetchall()
            ids = [int(r["item_id"]) for r in rows]
        except sqlite3.Error:
            ids = []
        if ids:
            return ids
        like = "%" + kw.replace("%", "") + "%"
        rows = self.conn.execute(
            """SELECT id, subtitle_path FROM items WHERE title LIKE ? OR orig_title LIKE ?
               OR orig_desc LIKE ? OR uploader LIKE ? OR tags LIKE ? OR subtitle_text LIKE ?
               ORDER BY id DESC LIMIT ?""",
            (like, like, like, like, like, like, limit)).fetchall()
        ids = [int(r["id"]) for r in rows]
        # 两字中文查询达不到 trigram 最小长度; LIKE 再扫一遍字幕文件(本地小规模可承受)。
        try:
            rows = self.conn.execute(
                "SELECT id, subtitle_path FROM items WHERE subtitle_path != '' ORDER BY id DESC LIMIT 500").fetchall()
            for r in rows:
                if int(r["id"]) in ids or len(ids) >= limit:
                    continue
                try:
                    if kw in Path(r["subtitle_path"]).read_text(encoding="utf-8", errors="replace"):
                        ids.append(int(r["id"]))
                except Exception:
                    pass
        except sqlite3.Error:
            pass
        return ids[:limit]

    def scheduled_items(self, start: int = 0, end: int = 0, limit: int = 500) -> list[dict]:
        """发布日历: 定时稿(dtime)与已发布稿按时间归并。"""
        end = end or (start + 31 * 86400)
        return [dict(r) for r in self.conn.execute(
            """SELECT * FROM items WHERE (dtime BETWEEN ? AND ?) OR (published_at BETWEEN ? AND ?)
               ORDER BY COALESCE(NULLIF(dtime,0), published_at, updated_at) ASC LIMIT ?""",
            (start, end, start, end, limit)).fetchall()]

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
        """今日已发布数(每日投稿限额用)。片库条目是手动私密上传, 不占公开投稿额度。"""
        return self.conn.execute(
            "SELECT COUNT(*) c FROM items WHERE published_at >= ? AND COALESCE(series_id,0)=0",
            (_today_start(),)).fetchone()["c"]

    def is_published_today(self, item_id: int) -> bool:
        """该条目是否已计入今日发布数; 补投同一条目不应重复占每日额度。"""
        row = self.conn.execute(
            "SELECT 1 x FROM items WHERE id=? AND published_at >= ? AND COALESCE(series_id,0)=0",
            (item_id, _today_start())).fetchone()
        return bool(row)

    # ── v8 私人片库 ──
    _SERIES_COLS = ("title", "orig_title", "kind", "year", "glossary", "collection", "note", "tid",
                    "poster_path", "meta_src", "follow", "follow_q", "follow_season",
                    "follow_seen", "followed_at")

    def insert_series(self, title: str, **fields) -> int:
        now = _now()
        cols = {"title": title, **{k: v for k, v in fields.items() if k in self._SERIES_COLS}}
        keys = list(cols)
        with self._lock:
            cur = self.conn.execute(
                f"INSERT INTO series ({','.join(keys)},created_at,updated_at) "
                f"VALUES ({','.join('?' * len(keys))},?,?)", (*cols.values(), now, now))
            self.conn.commit()
            return cur.lastrowid

    def get_series(self, series_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM series WHERE id=?", (series_id,)).fetchone()
        return dict(row) if row else None

    def list_series(self) -> list[dict]:
        """片库列表, 带分集数与各状态计数(episodes/ready/published)。"""
        return [dict(r) for r in self.conn.execute(
            """SELECT s.*, COUNT(i.id) episodes,
                      SUM(i.status='ready') ready, SUM(i.status='published') published
               FROM series s LEFT JOIN items i ON i.series_id=s.id
               GROUP BY s.id ORDER BY s.updated_at DESC, s.id DESC""").fetchall()]

    def update_series(self, series_id: int, **fields):
        fields = {k: v for k, v in fields.items() if k in self._SERIES_COLS}
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self.conn.execute(f"UPDATE series SET {cols} WHERE id=?", (*fields.values(), series_id))
            self.conn.commit()

    def delete_series(self, series_id: int):
        """删剧集分组; 分集条目保留(解除归属), 文件与发布记录不动。"""
        with self._lock:
            self.conn.execute("UPDATE items SET series_id=0 WHERE series_id=?", (series_id,))
            self.conn.execute("DELETE FROM series WHERE id=?", (series_id,))
            self.conn.commit()

    def series_items(self, series_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM items WHERE series_id=? ORDER BY season, episode, id",
            (series_id,)).fetchall()]

    def downloaded_today(self) -> int:
        """今日计入额度的完成下载数。手动点名/片库 download_quota=0, 不消耗自动批量额度。"""
        start = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d")))
        return self.conn.execute(
            "SELECT COUNT(*) c FROM items WHERE downloaded_at >= ? AND download_quota = 1", (start,)
        ).fetchone()["c"]
