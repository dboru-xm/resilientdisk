"""SQLite 存储：扫描记录、坏块/慢块标注、文件映射缓存、断点进度。

扫描计划（region 列表）较大，单独以 JSONL 存放在数据目录下，
数据库只保存路径与统计，避免几十万行 region 拖慢 SQLite。
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from .util import now_iso, to_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    label TEXT DEFAULT '',
    fs_type TEXT DEFAULT '',
    sector_size INTEGER DEFAULT 512,
    cluster_size INTEGER DEFAULT 0,
    total_bytes INTEGER DEFAULT 0,
    started_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT '',
    finished_at TEXT DEFAULT '',
    status TEXT DEFAULT 'running',
    config_json TEXT DEFAULT '{}',
    stats_json TEXT DEFAULT '{}',
    plan_path TEXT DEFAULT '',
    plan_regions INTEGER DEFAULT 0,
    plan_bytes INTEGER DEFAULT 0,
    resume_region INTEGER DEFAULT 0,
    resume_offset INTEGER DEFAULT 0,
    resume_pass INTEGER DEFAULT 1,
    verify_json TEXT DEFAULT '',
    error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rescan_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    cursor INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    pass INTEGER DEFAULT 2,
    recovered_bytes INTEGER DEFAULT 0,
    bad_bytes INTEGER DEFAULT 0,
    region_idx INTEGER DEFAULT -1,
    label TEXT DEFAULT '',
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_rescan_scan ON rescan_queue(scan_id, status, start);
CREATE TABLE IF NOT EXISTS device_bindings (
    volume TEXT PRIMARY KEY,
    target TEXT DEFAULT '',
    disk_instance TEXT DEFAULT '',
    usb_instance TEXT DEFAULT '',
    hub_instance TEXT DEFAULT '',
    disk_number INTEGER DEFAULT -1,
    is_usb INTEGER DEFAULT 0,
    label TEXT DEFAULT '',
    filesystem TEXT DEFAULT '',
    total_bytes INTEGER DEFAULT 0,
    volume_serial INTEGER DEFAULT 0,
    captured_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
-- v1.1.0：4K 定点回扫（surgical）队列；按 (scan_id, image) 维护游标，支持断点续传。
CREATE TABLE IF NOT EXISTS surgical_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    image TEXT DEFAULT '',
    filter_key TEXT DEFAULT '',
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    cursor INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    recovered_bytes INTEGER DEFAULT 0,
    bad_bytes INTEGER DEFAULT 0,
    created_at TEXT DEFAULT '',
    updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_surgical_scan ON surgical_queue(scan_id, image, status, start);
CREATE TABLE IF NOT EXISTS bad_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    state TEXT NOT NULL,
    duration_ms INTEGER DEFAULT 0,
    attempts INTEGER DEFAULT 1,
    error TEXT DEFAULT '',
    region_idx INTEGER DEFAULT -1,
    label TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_bad_scan_start ON bad_blocks(scan_id, start);
-- v1.2.0：被确认可读并找回的区间历史（Pass 2 / surgical / inline surgical），供 verify 抽检。
CREATE TABLE IF NOT EXISTS recovered_ranges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    source TEXT DEFAULT '',
    created_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_recovered_scan ON recovered_ranges(scan_id, start);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    size INTEGER DEFAULT 0,
    allocated INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    runs TEXT DEFAULT '[]',
    risky INTEGER DEFAULT 0,
    system INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_files_scan ON files(scan_id);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_SCAN_FIELDS = {
    "label", "fs_type", "sector_size", "cluster_size", "total_bytes", "updated_at",
    "finished_at", "status", "config_json", "stats_json", "plan_path", "plan_regions",
    "plan_bytes", "resume_region", "resume_offset", "resume_pass", "error",
    # v1.1.0：盘符漂移纠正后允许把 target 更新为新盘符路径
    "target",
    # v1.2.0：verify 子命令结果
    "verify_json",
}

_RESCAN_FIELDS = {
    "start", "end", "cursor", "status", "pass", "recovered_bytes", "bad_bytes",
    "region_idx", "label", "updated_at",
}

_SURGICAL_FIELDS = {
    "start", "end", "cursor", "status", "recovered_bytes", "bad_bytes", "updated_at",
}


def default_data_dir() -> Path:
    env = os.environ.get("RESILIENTDISK_DATA")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "ResilientDisk"


def default_db_path() -> Path:
    return default_data_dir() / "resilientdisk.db"


def row_dict(row) -> dict:
    """把 sqlite3.Row / dict / None 统一成普通 dict。

    sqlite3.Row **只支持** ``row["key"]`` 下标，没有 ``.get()``；
    任何可能来自数据库查询的行对象，在需要 ``.get()`` 语义前都必须先经过这里，
    否则会抛 ``AttributeError: 'sqlite3.Row' object has no attribute 'get'``。
    """
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    keys = getattr(row, "keys", None)
    if callable(keys):
        try:
            return {key: row[key] for key in keys()}
        except (IndexError, KeyError, TypeError):
            pass
    try:
        return dict(row)
    except (TypeError, ValueError):
        return {}


def row_get(row, key: str, default=None):
    """安全读取 sqlite3.Row / dict 的字段（等价于 dict.get，但不会崩）。

    优先使用调用方建议的写法：``row[key] if key in row.keys() else default``。
    """
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    keys = getattr(row, "keys", None)
    if callable(keys):
        try:
            return row[key] if key in keys() else default
        except (IndexError, KeyError, TypeError):
            return default
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir = self.path.parent
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._ensure_columns()
        self._conn.commit()

    def _ensure_columns(self) -> None:
        """轻量迁移：老库缺少的列直接补上。"""
        additions = {
            "bad_blocks": {
                "label": "TEXT DEFAULT ''",
                "created_at": "TEXT DEFAULT ''",
            },
            "scans": {
                "resume_pass": "INTEGER DEFAULT 1",
                "verify_json": "TEXT DEFAULT ''",
            },
            "device_bindings": {
                "volume_serial": "INTEGER DEFAULT 0",
            },
            "surgical_queue": {
                "filter_key": "TEXT DEFAULT ''",
            },
        }
        for table, columns in additions.items():
            existing = {row["name"] for row in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns.items():
                if name not in existing:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    # ---- 生命周期 -------------------------------------------------
    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- 扫描记录 -------------------------------------------------
    def create_scan(
        self,
        target: str,
        target_kind: str,
        label: str = "",
        fs_type: str = "",
        sector_size: int = 512,
        cluster_size: int = 0,
        total_bytes: int = 0,
        config: dict | None = None,
    ) -> int:
        now = now_iso()
        cur = self._conn.execute(
            """INSERT INTO scans (target, target_kind, label, fs_type, sector_size,
                   cluster_size, total_bytes, started_at, updated_at, status, config_json)
               VALUES (?,?,?,?,?,?,?,?,?,'running',?)""",
            (
                target,
                target_kind,
                label,
                fs_type,
                int(sector_size),
                int(cluster_size),
                int(total_bytes),
                now,
                now,
                to_json(config or {}, compact=True),
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def update_scan(self, scan_id: int, **fields) -> None:
        unknown = set(fields) - _SCAN_FIELDS
        if unknown:
            raise ValueError(f"未知字段: {sorted(unknown)}")
        if not fields:
            return
        fields.setdefault("updated_at", now_iso())
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self._conn.execute(
            f"UPDATE scans SET {assignments} WHERE id = ?", (*fields.values(), scan_id)
        )
        self._conn.commit()

    def get_scan(self, scan_id: int) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()

    def list_scans(self, limit: int = 50) -> list[sqlite3.Row]:
        return list(
            self._conn.execute("SELECT * FROM scans ORDER BY id DESC LIMIT ?", (limit,))
        )

    def unfinished_scan(self, target: str | None = None) -> sqlite3.Row | None:
        if target:
            row = self._conn.execute(
                """SELECT * FROM scans WHERE status IN ('running','paused','device_lost')
                   AND target = ? ORDER BY id DESC LIMIT 1""",
                (target,),
            ).fetchone()
        else:
            row = self._conn.execute(
                """SELECT * FROM scans WHERE status IN ('running','paused','device_lost')
                   ORDER BY id DESC LIMIT 1"""
            ).fetchone()
        return row

    def list_unfinished_scans(self, limit: int = 100) -> list[sqlite3.Row]:
        """V1.3.0：按最后活动时间倒序列出 paused/device_lost/running 未完成扫描。"""
        return list(
            self._conn.execute(
                """SELECT * FROM scans
                   WHERE status IN ('running','paused','device_lost')
                   ORDER BY COALESCE(NULLIF(updated_at, ''), started_at) DESC, id DESC
                   LIMIT ?""",
                (max(1, int(limit)),),
            )
        )

    def latest_unfinished_scan(self) -> sqlite3.Row | None:
        """V1.3.0：最近一次有活动的未完成扫描（供 resume --latest）。"""
        return self._conn.execute(
            """SELECT * FROM scans
               WHERE status IN ('running','paused','device_lost')
               ORDER BY COALESCE(NULLIF(updated_at, ''), started_at) DESC, id DESC
               LIMIT 1"""
        ).fetchone()

    def latest_done_scan(self, target: str) -> sqlite3.Row | None:
        """同一目标最近一次完成的扫描（用于坏块黑名单）。"""
        return self._conn.execute(
            "SELECT * FROM scans WHERE target = ? AND status = 'done' ORDER BY id DESC LIMIT 1",
            (target,),
        ).fetchone()

    def save_progress(
        self,
        scan_id: int,
        region: int,
        offset: int,
        stats: dict | None = None,
        pass_no: int = 1,
    ) -> None:
        self.update_scan(
            scan_id,
            resume_region=int(region),
            resume_offset=int(offset),
            resume_pass=int(pass_no),
        )
        if stats is not None:
            self.merge_stats(scan_id, stats)

    def merge_stats(self, scan_id: int, stats: dict) -> None:
        row = self.get_scan(scan_id)
        if row is None:
            return
        merged = json.loads(row["stats_json"] or "{}")
        merged.update(stats)
        self._conn.execute(
            "UPDATE scans SET stats_json = ?, updated_at = ? WHERE id = ?",
            (to_json(merged, compact=True), now_iso(), scan_id),
        )
        self._conn.commit()

    def stats(self, scan_id: int) -> dict:
        row = self.get_scan(scan_id)
        if row is None:
            return {}
        return json.loads(row["stats_json"] or "{}")

    def update_config(self, scan_id: int, **values) -> None:
        """合并写入 config_json（用于记录镜像路径、报告目录等）。"""
        row = self.get_scan(scan_id)
        if row is None:
            return
        merged = json.loads(row["config_json"] or "{}")
        merged.update(values)
        self.update_scan(scan_id, config_json=to_json(merged, compact=True))

    # ---- 设备 InstanceID 绑定（自动软复位用） --------------------
    @staticmethod
    def _volume_key(volume: str) -> str:
        text = str(volume or "").strip().upper()
        if text.startswith("\\\\.\\"):
            text = text[4:]
        return text.rstrip("\\").rstrip(":")

    def save_device_binding(
        self,
        volume: str,
        target: str = "",
        disk_instance: str = "",
        usb_instance: str = "",
        hub_instance: str = "",
        disk_number: int = -1,
        is_usb: bool = False,
        label: str = "",
        filesystem: str = "",
        total_bytes: int = 0,
        volume_serial: int = 0,
    ) -> str:
        """保存“盘符 → 物理磁盘 PNPDeviceID / USB 父设备”绑定。

        ``volume_serial`` 是卷序列号，V1.1.0 用于盘符漂移时的兜底匹配
        （设备换了 USB 口后 InstanceID 可能变，但卷序列号不变）。
        """
        key = self._volume_key(volume)
        if not key:
            raise ValueError("卷标识不能为空")
        now = now_iso()
        self._conn.execute(
            """INSERT INTO device_bindings
                   (volume, target, disk_instance, usb_instance, hub_instance,
                    disk_number, is_usb, label, filesystem, total_bytes, volume_serial,
                    captured_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(volume) DO UPDATE SET
                    target = excluded.target,
                    disk_instance = excluded.disk_instance,
                    usb_instance = excluded.usb_instance,
                    hub_instance = excluded.hub_instance,
                    disk_number = excluded.disk_number,
                    is_usb = excluded.is_usb,
                    label = excluded.label,
                    filesystem = excluded.filesystem,
                    total_bytes = excluded.total_bytes,
                    volume_serial = excluded.volume_serial,
                    updated_at = excluded.updated_at""",
            (
                key,
                target,
                disk_instance,
                usb_instance,
                hub_instance,
                int(disk_number),
                1 if is_usb else 0,
                label,
                filesystem,
                int(total_bytes),
                int(volume_serial),
                now,
                now,
            ),
        )
        self._conn.commit()
        return key

    def get_device_binding(self, volume: str) -> sqlite3.Row | None:
        key = self._volume_key(volume)
        if not key:
            return None
        return self._conn.execute(
            "SELECT * FROM device_bindings WHERE volume = ?", (key,)
        ).fetchone()

    def list_device_bindings(self) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                "SELECT * FROM device_bindings ORDER BY volume"
            )
        )

    def delete_device_binding(self, volume: str) -> None:
        key = self._volume_key(volume)
        if key:
            self._conn.execute("DELETE FROM device_bindings WHERE volume = ?", (key,))
            self._conn.commit()

    # ---- 扫描计划 -------------------------------------------------
    def _plan_path(self, scan_id: int) -> Path:
        return self.data_dir / "scans" / str(scan_id) / "plan.jsonl"

    def save_plan(self, scan_id: int, regions) -> int:
        """regions: 可迭代 (start, end, kind, label, idx)；返回写入条数。"""
        path = self._plan_path(scan_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with open(path, "w", encoding="utf-8") as handle:
            for start, end, kind, label, idx in regions:
                handle.write(
                    json.dumps([int(start), int(end), kind, label, int(idx)], ensure_ascii=False) + "\n"
                )
                count += 1
        size = path.stat().st_size
        self.update_scan(
            scan_id,
            plan_path=str(path.relative_to(self.data_dir)),
            plan_regions=count,
            plan_bytes=size,
        )
        return count

    def load_plan(self, scan_id: int) -> list[tuple[int, int, str, str, int]]:
        row = self.get_scan(scan_id)
        if row is None or not row["plan_path"]:
            return []
        path = self.data_dir / row["plan_path"]
        if not path.exists():
            return []
        regions = []
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                start, end, kind, label, idx = json.loads(line)
                regions.append((int(start), int(end), kind, label, int(idx)))
        return regions

    # ---- 坏块/慢块 ------------------------------------------------
    def add_bad_block(
        self,
        scan_id: int,
        start: int,
        end: int,
        state: str,
        duration_ms: int = 0,
        attempts: int = 1,
        error: str = "",
        region_idx: int = -1,
        label: str = "",
    ) -> None:
        self._conn.execute(
            """INSERT INTO bad_blocks (scan_id, start, end, state, duration_ms, attempts, error,
                   region_idx, label, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                scan_id,
                int(start),
                int(end),
                state,
                int(duration_ms),
                int(attempts),
                error,
                int(region_idx),
                label,
                now_iso(),
            ),
        )
        self._conn.commit()

    def bad_blocks(self, scan_id: int, state: str | None = None) -> list[sqlite3.Row]:
        if state:
            return list(
                self._conn.execute(
                    "SELECT * FROM bad_blocks WHERE scan_id = ? AND state = ? ORDER BY start",
                    (scan_id, state),
                )
            )
        return list(
            self._conn.execute(
                "SELECT * FROM bad_blocks WHERE scan_id = ? ORDER BY start", (scan_id,)
            )
        )

    def bad_summary(self, scan_id: int) -> dict:
        rows = self._conn.execute(
            "SELECT state, COUNT(*) AS n, SUM(end - start) AS total FROM bad_blocks WHERE scan_id = ? GROUP BY state",
            (scan_id,),
        )
        summary = {"bad_blocks": 0, "bad_bytes": 0, "slow_blocks": 0, "slow_bytes": 0}
        for row in rows:
            if row["state"] == "bad":
                summary["bad_blocks"] = int(row["n"])
                summary["bad_bytes"] = int(row["total"] or 0)
            else:
                summary["slow_blocks"] = int(row["n"])
                summary["slow_bytes"] = int(row["total"] or 0)
        return summary

    # ---- 第二轮回头补扫队列 --------------------------------------
    def add_rescan_interval(
        self,
        scan_id: int,
        start: int,
        end: int,
        region_idx: int = -1,
        label: str = "",
        reason: str = "",
    ) -> int | None:
        """记录一段“逃逸跳过、尚未逐 4K 验证”的区间。

        与已有 pending/partial 区间重叠时合并，避免续传时重复排队。
        """
        start, end = int(start), int(end)
        if end <= start:
            return None
        rows = list(
            self._conn.execute(
                "SELECT * FROM rescan_queue WHERE scan_id = ? AND status IN ('pending','partial') ORDER BY start",
                (int(scan_id),),
            )
        )
        merged_start, merged_end = start, end
        cursor = start
        merged_ids: list[int] = []
        for row in rows:
            rs, re_ = int(row["start"]), int(row["end"])
            if re_ < merged_start or rs > merged_end:
                continue
            merged_start = min(merged_start, rs)
            merged_end = max(merged_end, re_)
            merged_ids.append(int(row["id"]))
            cursor = min(cursor, int(row["cursor"] or rs))
        if merged_ids:
            placeholders = ",".join("?" for _ in merged_ids)
            self._conn.execute(
                f"DELETE FROM rescan_queue WHERE id IN ({placeholders})", merged_ids
            )
        now = now_iso()
        cur = self._conn.execute(
            """INSERT INTO rescan_queue
                   (scan_id, start, end, cursor, status, pass, region_idx, label, created_at, updated_at)
               VALUES (?,?,?,?,'pending',2,?,?,?,?)""",
            (
                int(scan_id),
                merged_start,
                merged_end,
                max(merged_start, min(cursor, merged_end)),
                int(region_idx),
                label,
                now,
                now,
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def pending_rescans(self, scan_id: int) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                """SELECT * FROM rescan_queue
                   WHERE scan_id = ? AND status IN ('pending','partial')
                   ORDER BY start, id""",
                (int(scan_id),),
            )
        )

    def rescan_jobs(self, scan_id: int) -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                "SELECT * FROM rescan_queue WHERE scan_id = ? ORDER BY start, id",
                (int(scan_id),),
            )
        )

    def update_rescan_job(self, job_id: int, **fields) -> None:
        unknown = set(fields) - _RESCAN_FIELDS
        if unknown:
            raise ValueError(f"未知补扫字段: {sorted(unknown)}")
        if not fields:
            return
        fields.setdefault("updated_at", now_iso())
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self._conn.execute(
            f"UPDATE rescan_queue SET {assignments} WHERE id = ?",
            (*fields.values(), int(job_id)),
        )
        self._conn.commit()

    def rescan_summary(self, scan_id: int) -> dict:
        row = self._conn.execute(
            """SELECT COUNT(*) AS jobs,
                      SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done_jobs,
                      SUM(CASE WHEN status IN ('pending','partial') THEN 1 ELSE 0 END) AS pending_jobs,
                      SUM(recovered_bytes) AS recovered_bytes,
                      SUM(bad_bytes) AS bad_bytes
               FROM rescan_queue WHERE scan_id = ?""",
            (int(scan_id),),
        ).fetchone()
        return {
            "jobs": int(row["jobs"] or 0) if row else 0,
            "done_jobs": int(row["done_jobs"] or 0) if row else 0,
            "pending_jobs": int(row["pending_jobs"] or 0) if row else 0,
            "recovered_bytes": int(row["recovered_bytes"] or 0) if row else 0,
            "bad_bytes": int(row["bad_bytes"] or 0) if row else 0,
        }

    def _insert_bad_like(self, row: sqlite3.Row, start: int, end: int) -> None:
        self._conn.execute(
            """INSERT INTO bad_blocks (scan_id, start, end, state, duration_ms, attempts,
                   error, region_idx, label, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                int(row["scan_id"]),
                int(start),
                int(end),
                row["state"],
                int(row["duration_ms"] or 0),
                int(row["attempts"] or 1),
                row["error"] or "",
                int(row["region_idx"] if row["region_idx"] is not None else -1),
                row["label"] or "",
                row["created_at"] or now_iso(),
            ),
        )

    def record_recovered_range(
        self, scan_id: int, start: int, end: int, source: str = "", commit: bool = True
    ) -> None:
        """记录“先判坏后找回”的区间，供 verify 抽检与报告追溯。"""
        start, end = int(start), int(end)
        if end <= start:
            return
        self._conn.execute(
            """INSERT INTO recovered_ranges (scan_id, start, end, source, created_at)
               VALUES (?,?,?,?,?)""",
            (int(scan_id), start, end, str(source or ""), now_iso()),
        )
        if commit:
            self._conn.commit()

    def recovered_ranges(self, scan_id: int, source: str | None = None) -> list[sqlite3.Row]:
        if source is None:
            return list(
                self._conn.execute(
                    "SELECT * FROM recovered_ranges WHERE scan_id = ? ORDER BY start, id",
                    (int(scan_id),),
                )
            )
        return list(
            self._conn.execute(
                """SELECT * FROM recovered_ranges
                   WHERE scan_id = ? AND source = ? ORDER BY start, id""",
                (int(scan_id), str(source)),
            )
        )

    def resolved_bad_range(
        self, scan_id: int, start: int, end: int, source: str = ""
    ) -> int:
        """第二轮补扫读到健康数据后，从坏块表中剔除对应区间。

        逃逸模式记录的坏区是保守估计；补扫确认其中某些 4K 可读后，报告应只保留
        真正读不出来的片段。返回被调整的坏块行数。

        V1.2.0：在裁剪前把真正被这次找回覆盖的坏块交集写入 ``recovered_ranges``，
        供 ``verify`` 抽检“先判坏后找回”的 4K 区间。
        """
        start, end = int(start), int(end)
        if end <= start:
            return 0
        rows = list(
            self._conn.execute(
                """SELECT * FROM bad_blocks
                   WHERE scan_id = ? AND state = 'bad' AND start < ? AND end > ?""",
                (int(scan_id), end, start),
            )
        )
        if not rows:
            return 0
        recovered_now: list[tuple[int, int]] = []
        for row in rows:
            rs, re_ = int(row["start"]), int(row["end"])
            hit_start, hit_end = max(rs, start), min(re_, end)
            if hit_end > hit_start:
                recovered_now.append((hit_start, hit_end))
            if rs < start:
                self._conn.execute(
                    "UPDATE bad_blocks SET end = ? WHERE id = ?", (start, int(row["id"]))
                )
                if re_ > end:
                    self._insert_bad_like(row, end, re_)
            elif re_ > end:
                self._conn.execute(
                    "UPDATE bad_blocks SET start = ? WHERE id = ?", (end, int(row["id"]))
                )
            else:
                self._conn.execute("DELETE FROM bad_blocks WHERE id = ?", (int(row["id"]),))
        for hit_start, hit_end in recovered_now:
            self.record_recovered_range(
                scan_id, hit_start, hit_end, source=source, commit=False
            )
        self._conn.commit()
        return len(rows)

    def bad_covered(self, scan_id: int, start: int, end: int) -> bool:
        """该区间是否已被某条 bad 记录覆盖（补扫失败时避免重复记录）。"""
        row = self._conn.execute(
            """SELECT 1 FROM bad_blocks
               WHERE scan_id = ? AND state = 'bad' AND start <= ? AND end >= ?
               LIMIT 1""",
            (int(scan_id), int(start), int(end)),
        ).fetchone()
        return row is not None

    # ---- 4K 定点回扫（surgical）队列 ------------------------------
    def ensure_surgical_queue(
        self, scan_id: int, image: str = "", ranges=None, filter_key: str = ""
    ) -> int:
        """为一次扫描准备 surgical 队列；已有队列则直接复用（断点续传）。

        队列按 ``scan_id`` 唯一维护：如果调用方换了镜像路径，或者换了过滤条件
        （``filter_key``，如 ``--offset-start/--offset-end/--file``），说明进度
        语义已变，此时清空旧队列，用调用方传入的当前命中区间重建——已经找回的
        区间早已从坏块表剔除，重建不会重复扫。完成一次带过滤的扫描后，再执行
        不带过滤的命令（``filter_key=""``）会重建为全部剩余坏块，继续扫剩下的。

        返回本次新建的任务数（复用已有队列时返回 0）。
        """
        scan_id = int(scan_id)
        wanted = (str(image or ""), str(filter_key or ""))
        signatures = {
            (str(row["image"] or ""), str(row["filter_key"] or ""))
            for row in self._conn.execute(
                "SELECT DISTINCT image, filter_key FROM surgical_queue WHERE scan_id = ?",
                (scan_id,),
            )
        }
        if signatures and signatures != {wanted}:
            self._conn.execute("DELETE FROM surgical_queue WHERE scan_id = ?", (scan_id,))
            self._conn.commit()
        existing = self._conn.execute(
            """SELECT COUNT(*) AS n FROM surgical_queue
               WHERE scan_id = ? AND image = ? AND filter_key = ?""",
            (scan_id, wanted[0], wanted[1]),
        ).fetchone()
        if existing and int(existing["n"]) > 0:
            return 0
        now = now_iso()
        rows = []
        for start, end in ranges or []:
            start, end = int(start), int(end)
            if end <= start:
                continue
            rows.append(
                (
                    scan_id, wanted[0], wanted[1], start, end, start, "pending",
                    0, 0, now, now,
                )
            )
        if rows:
            self._conn.executemany(
                """INSERT INTO surgical_queue
                       (scan_id, image, filter_key, start, end, cursor, status,
                        recovered_bytes, bad_bytes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                rows,
            )
            self._conn.commit()
        return len(rows)

    def pending_surgicals(self, scan_id: int, image: str = "") -> list[sqlite3.Row]:
        return list(
            self._conn.execute(
                """SELECT * FROM surgical_queue
                   WHERE scan_id = ? AND image = ? AND status IN ('pending','partial')
                   ORDER BY start, id""",
                (int(scan_id), str(image or "")),
            )
        )

    def surgical_jobs(self, scan_id: int, image: str | None = None) -> list[sqlite3.Row]:
        if image is None:
            return list(
                self._conn.execute(
                    "SELECT * FROM surgical_queue WHERE scan_id = ? ORDER BY start, id",
                    (int(scan_id),),
                )
            )
        return list(
            self._conn.execute(
                "SELECT * FROM surgical_queue WHERE scan_id = ? AND image = ? ORDER BY start, id",
                (int(scan_id), str(image or "")),
            )
        )

    def update_surgical_job(self, job_id: int, **fields) -> None:
        unknown = set(fields) - _SURGICAL_FIELDS
        if unknown:
            raise ValueError(f"未知定点回扫字段: {sorted(unknown)}")
        if not fields:
            return
        fields.setdefault("updated_at", now_iso())
        assignments = ", ".join(f"{key} = ?" for key in fields)
        self._conn.execute(
            f"UPDATE surgical_queue SET {assignments} WHERE id = ?",
            (*fields.values(), int(job_id)),
        )
        self._conn.commit()

    def surgical_summary(self, scan_id: int, image: str | None = None) -> dict:
        sql = """SELECT COUNT(*) AS jobs,
                        SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done_jobs,
                        SUM(CASE WHEN status IN ('pending','partial') THEN 1 ELSE 0 END) AS pending_jobs,
                        SUM(recovered_bytes) AS recovered_bytes,
                        SUM(bad_bytes) AS bad_bytes
                 FROM surgical_queue WHERE scan_id = ?"""
        params: list = [int(scan_id)]
        if image is not None:
            sql += " AND image = ?"
            params.append(str(image or ""))
        row = self._conn.execute(sql, params).fetchone()
        return {
            "jobs": int(row["jobs"] or 0) if row else 0,
            "done_jobs": int(row["done_jobs"] or 0) if row else 0,
            "pending_jobs": int(row["pending_jobs"] or 0) if row else 0,
            "recovered_bytes": int(row["recovered_bytes"] or 0) if row else 0,
            "bad_bytes": int(row["bad_bytes"] or 0) if row else 0,
        }

    # ---- 文件映射缓存 ---------------------------------------------
    def save_files(self, scan_id: int, entries, risky: set[str] | None = None) -> int:
        risky = risky or set()
        rows = []
        for entry in entries:
            rows.append(
                (
                    scan_id,
                    entry.path,
                    int(entry.size),
                    int(entry.allocated),
                    float(entry.mtime or 0),
                    to_json([list(run) for run in entry.runs], compact=True),
                    1 if entry.path in risky else 0,
                    1 if getattr(entry, "system", False) else 0,
                )
            )
        self._conn.executemany(
            """INSERT INTO files (scan_id, path, size, allocated, mtime, runs, risky, system)
               VALUES (?,?,?,?,?,?,?,?)""",
            rows,
        )
        self._conn.commit()
        return len(rows)

    def files(
        self,
        scan_id: int,
        limit: int | None = None,
        risky_only: bool = False,
        grep: str | None = None,
        order_by: str = "size DESC",
    ) -> list[sqlite3.Row]:
        sql = "SELECT * FROM files WHERE scan_id = ?"
        params: list = [scan_id]
        if risky_only:
            sql += " AND risky = 1"
        if grep:
            sql += " AND path LIKE ?"
            params.append(f"%{grep}%")
        sql += f" ORDER BY {order_by}"
        if limit:
            sql += " LIMIT ?"
            params.append(int(limit))
        return list(self._conn.execute(sql, params))

    def file_count(self, scan_id: int) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS n FROM files WHERE scan_id = ?", (scan_id,)).fetchone()
        return int(row["n"] if row else 0)
