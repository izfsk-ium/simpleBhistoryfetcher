from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from typing import Callable, Iterable

import requests
from PIL import Image


class GlobalVariable:
    DB_Name = "db.bilibili.sqlite3"


class Helper:
    @staticmethod
    def get_image_as_binary(url: str, max_size: int = 512, quality: int = 85) -> bytes | None:
        if not url:
            return None

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0.0.0 Safari/537.36"
        }
        try:
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()
            with Image.open(BytesIO(response.content)) as image:
                image = image.convert("RGB")
                image.thumbnail((max_size, max_size))
                output_data = BytesIO()
                image.save(output_data, format="JPEG", quality=quality, optimize=True)
                return output_data.getvalue()
        except (requests.RequestException, OSError, ValueError) as error:
            print(f"封面下载或处理失败，将保存无封面记录：{error}")
            return None


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _format_readable_time(value: object) -> str | None:
    """Format a timestamp (or legacy text) as ISO 8601 local time."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, str):
            try:
                moment = datetime.fromisoformat(value)
            except ValueError:
                moment = datetime.fromtimestamp(float(value))
        else:
            moment = datetime.fromtimestamp(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError, OSError, OverflowError):
        return None
    return moment.isoformat(timespec="seconds")


ISO_TIME_PATTERN = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"

EXTRA_COLUMNS = (
    ("uri", "TEXT"),
    ("oid", "INTEGER"),
    ("epid", "INTEGER"),
    ("cid", "INTEGER"),
    ("page", "INTEGER"),
    ("kid", "INTEGER"),
    ("videos", "INTEGER"),
    ("author_mid", "INTEGER"),
    ("author_face", "TEXT"),
    ("badge", "TEXT"),
    ("show_title", "TEXT"),
    ("current", "TEXT"),
    ("total", "INTEGER"),
    ("new_desc", "TEXT"),
    ("is_finish", "INTEGER"),
    ("is_fav", "INTEGER"),
    ("live_status", "INTEGER"),
    ("business", "TEXT"),
    ("dt", "INTEGER"),
    ("covers", "TEXT"),
)


def _derive_uri(entry_type: str, bvid: str) -> str | None:
    """Best-effort original URL for rows imported before uri was stored."""
    if not bvid:
        return None
    if entry_type == "video" and bvid.startswith("BV"):
        return f"https://www.bilibili.com/video/{bvid}"
    if entry_type == "live" and bvid.startswith("LIVE"):
        return f"https://live.bilibili.com/{bvid[4:]}"
    if entry_type == "article" and bvid.startswith("ARTICLE"):
        return f"https://www.bilibili.com/read/cv{bvid[7:]}"
    return None


@dataclass
class HistoryEntry:
    title: str
    subtitle: str | None
    time: float
    progress: int
    video_length: int
    cover_url: str
    cover: bytes | None
    bvid: str
    part: str
    type: str
    platform: str
    author: str
    tag_name: str
    category: str
    source_key: str
    uri: str
    oid: int
    epid: int
    cid: int
    page: int
    kid: int
    videos: int
    author_mid: int
    author_face: str
    badge: str
    show_title: str
    current: str
    total: int
    new_desc: str
    is_finish: int
    is_fav: int
    live_status: int
    business: str
    dt: int
    covers: str

    @classmethod
    def from_api_record(cls, item: dict) -> HistoryEntry:
        history = item.get("history") or {}
        business = str(history.get("business") or "")
        oid = _integer(history.get("oid"))
        epid = _integer(history.get("epid"))
        page = _integer(history.get("page"), 1)
        view_at = _integer(item.get("view_at"))
        bvid = str(history.get("bvid") or "")

        if business in ("archive", "pgc"):
            entry_type = "video"
        elif business == "live":
            entry_type = "live"
            bvid = bvid or f"LIVE{oid}"
        elif business in ("article", "article-list"):
            entry_type = "article"
            bvid = bvid or f"ARTICLE{oid}"
        else:
            raise ValueError(f"不支持的历史业务类型：{business or '空'}")

        device_type = _integer(history.get("dt"))
        if device_type in (1, 3, 4, 5, 6, 7):
            platform = "Mobile"
        elif device_type in (2, 9):
            platform = "PC"
        else:
            platform = "Other"

        video_length = _integer(item.get("duration"))
        progress = _integer(item.get("progress"))
        if progress == -1:
            progress = video_length

        identity = [business, oid, epid, bvid, page, view_at]
        source_key = sha256(
            json.dumps(identity, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        return cls(
            title=str(item.get("title") or ""),
            subtitle=str(item["long_title"]) if item.get("long_title") is not None else None,
            time=float(view_at),
            progress=progress,
            video_length=video_length,
            cover_url=str(item.get("cover") or ""),
            cover=None,
            bvid=bvid,
            part=str(history.get("part") or ""),
            type=entry_type,
            platform=platform,
            author=str(item.get("author_name") or ""),
            tag_name=str(item.get("tag_name") or ""),
            category=str(item.get("main_category") or item.get("category") or ""),
            source_key=source_key,
            uri=str(item.get("uri") or ""),
            oid=oid,
            epid=epid,
            cid=_integer(history.get("cid")),
            page=page,
            kid=_integer(item.get("kid") or history.get("kid")),
            videos=_integer(item.get("videos") or history.get("videos")),
            author_mid=_integer(item.get("author_mid")),
            author_face=str(item.get("author_face") or ""),
            badge=str(item.get("badge") or ""),
            show_title=str(item.get("show_title") or ""),
            current=str(item.get("current") or ""),
            total=_integer(item.get("total")),
            new_desc=str(item.get("new_desc") or ""),
            is_finish=_integer(item.get("is_finish")),
            is_fav=_integer(item.get("is_fav")),
            live_status=_integer(item.get("live_status")),
            business=business,
            dt=device_type,
            covers=json.dumps(item.get("covers") or [], ensure_ascii=False),
        )


class DBManager:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else Path(__file__).resolve().parent / GlobalVariable.DB_Name
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        try:
            self._create_or_migrate_table()
        except Exception:
            self.conn.close()
            raise

    def _create_or_migrate_table(self) -> None:
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY,
                title TEXT,
                subtitle TEXT,
                image BLOB,
                time REAL,
                progress INTEGER,
                video_length INTEGER,
                bvid TEXT,
                part TEXT,
                type TEXT,
                platform TEXT,
                author TEXT,
                tag_name TEXT,
                category TEXT,
                source_key TEXT,
                time_text TEXT,
                uri TEXT,
                oid INTEGER,
                epid INTEGER,
                cid INTEGER,
                page INTEGER,
                kid INTEGER,
                videos INTEGER,
                author_mid INTEGER,
                author_face TEXT,
                badge TEXT,
                show_title TEXT,
                current TEXT,
                total INTEGER,
                new_desc TEXT,
                is_finish INTEGER,
                is_fav INTEGER,
                live_status INTEGER,
                business TEXT,
                dt INTEGER,
                covers TEXT
            )
            """
        )
        columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(history)").fetchall()
        }
        if "source_key" not in columns:
            self.conn.execute("ALTER TABLE history ADD COLUMN source_key TEXT")
        if "time_text" not in columns:
            self.conn.execute("ALTER TABLE history ADD COLUMN time_text TEXT")
        for name, sql_type in EXTRA_COLUMNS:
            if name not in columns:
                self.conn.execute(f"ALTER TABLE history ADD COLUMN {name} {sql_type}")
        self.conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_history_source_key "
            "ON history(source_key) WHERE source_key IS NOT NULL"
        )
        self._backfill_time_text()
        self._backfill_metadata()
        self.conn.commit()

    def _backfill_time_text(self) -> None:
        """Populate or normalize the readable time column from the Unix timestamp."""
        rows = self.conn.execute(
            "SELECT id, time FROM history "
            "WHERE time_text IS NULL OR time_text NOT GLOB ?",
            (ISO_TIME_PATTERN,),
        ).fetchall()
        updates = []
        for row_id, value in rows:
            formatted = _format_readable_time(value)
            if formatted:
                updates.append((formatted, row_id))
        if updates:
            self.conn.executemany(
                "UPDATE history SET time_text = ? WHERE id = ?", updates
            )

    def _backfill_metadata(self) -> None:
        """Fill only fields that can be derived reliably from existing rows."""
        columns = {
            row[1] for row in self.conn.execute("PRAGMA table_info(history)").fetchall()
        }
        required = {
            "id", "type", "bvid", "progress", "video_length",
            "uri", "business", "is_finish",
        }
        if not required.issubset(columns):
            return

        rows = self.conn.execute(
            "SELECT id, type, bvid, progress, video_length, uri, business, is_finish "
            "FROM history WHERE uri IS NULL "
            "OR (business IS NULL AND type IN ('live', 'article')) "
            "OR (is_finish IS NULL AND video_length > 0)"
        ).fetchall()
        updates = []
        for row_id, entry_type, bvid, progress, length, uri, business, is_finish in rows:
            new_uri = uri or _derive_uri(entry_type, bvid or "")
            new_business = business
            if new_business is None and entry_type in ("live", "article"):
                new_business = entry_type
            new_finish = is_finish
            if new_finish is None and (length or 0) > 0:
                new_finish = 1 if (progress or 0) >= length else 0
            if (new_uri, new_business, new_finish) != (uri, business, is_finish):
                updates.append((new_uri, new_business, new_finish, row_id))
        if updates:
            self.conn.executemany(
                "UPDATE history SET uri = COALESCE(?, uri), "
                "business = COALESCE(?, business), "
                "is_finish = COALESCE(?, is_finish) WHERE id = ?",
                updates,
            )

    def _is_legacy_duplicate(self, entry: HistoryEntry) -> bool:
        if not entry.bvid:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM history WHERE source_key IS NULL AND bvid = ? AND time = ? AND type = ? LIMIT 1",
            (entry.bvid, entry.time, entry.type),
        ).fetchone()
        return row is not None

    def insert_records(
        self,
        entries: Iterable[HistoryEntry],
        image_loader: Callable[[str], bytes | None] = Helper.get_image_as_binary,
        logger: Callable[[str], None] | None = None,
    ) -> int:
        inserted = 0
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            for entry in entries:
                exists = self.conn.execute(
                    "SELECT 1 FROM history WHERE source_key = ? LIMIT 1", (entry.source_key,)
                ).fetchone()
                if exists or self._is_legacy_duplicate(entry):
                    if logger:
                        logger(f"跳过重复：{entry.title} [{entry.bvid}]")
                    continue

                if entry.cover is None and entry.cover_url:
                    if logger:
                        logger(f"下载封面：{entry.cover_url}")
                    entry.cover = image_loader(entry.cover_url)
                self.conn.execute(
                    """
                    INSERT INTO history (
                        title, subtitle, image, time, time_text, progress, video_length,
                        bvid, part, type, platform, author, tag_name, category, source_key,
                        uri, oid, epid, cid, page, kid, videos, author_mid, author_face,
                        badge, show_title, current, total, new_desc, is_finish, is_fav,
                        live_status, business, dt, covers
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                              ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.title,
                        entry.subtitle,
                        entry.cover,
                        float(entry.time),
                        _format_readable_time(entry.time),
                        entry.progress,
                        entry.video_length,
                        entry.bvid,
                        entry.part,
                        entry.type,
                        entry.platform,
                        entry.author,
                        entry.tag_name,
                        entry.category,
                        entry.source_key,
                        entry.uri,
                        entry.oid,
                        entry.epid,
                        entry.cid,
                        entry.page,
                        entry.kid,
                        entry.videos,
                        entry.author_mid,
                        entry.author_face,
                        entry.badge,
                        entry.show_title,
                        entry.current,
                        entry.total,
                        entry.new_desc,
                        entry.is_finish,
                        entry.is_fav,
                        entry.live_status,
                        entry.business,
                        entry.dt,
                        entry.covers,
                    ),
                )
                inserted += 1
                if logger:
                    viewed_at = datetime.fromtimestamp(entry.time).strftime("%Y-%m-%d %H:%M:%S")
                    logger(f"写入：{viewed_at} {entry.type} {entry.title} [{entry.bvid}]")
            self.conn.commit()
            return inserted
        except Exception:
            self.conn.rollback()
            raise

    def close_db(self) -> None:
        self.conn.close()

    def __enter__(self) -> DBManager:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close_db()