# -*- coding: utf-8 -*-
"""SQLite-indexed disk thumbnail cache for large field-photo collections."""
from __future__ import annotations

import base64
import io
import sqlite3
import threading
import time
from pathlib import Path

from PIL import Image, ImageOps

from ..models import PhotoRecord
from ..utils.paths import user_cache_dir


class PhotoThumbnailCache:
    """Generate once, reuse many times, and prune the oldest cached thumbnails."""

    def __init__(self, root: Path | None = None, max_entries: int = 3000, max_bytes: int = 512 * 1024 * 1024) -> None:
        self.root = Path(root or (user_cache_dir() / "photo_thumbnails"))
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "thumbnail_cache.sqlite3"
        self.max_entries = max(100, int(max_entries))
        self.max_bytes = max(32 * 1024 * 1024, int(max_bytes))
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._last_prune_monotonic = 0.0
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), timeout=10, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS thumbnail_cache (
                    cache_key TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    source_size INTEGER NOT NULL,
                    source_mtime_ns INTEGER NOT NULL,
                    thumbnail_path TEXT NOT NULL,
                    thumbnail_size INTEGER NOT NULL DEFAULT 0,
                    width_px INTEGER NOT NULL DEFAULT 0,
                    height_px INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    last_access INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_thumbnail_cache_last_access
                    ON thumbnail_cache(last_access);
                CREATE INDEX IF NOT EXISTS idx_thumbnail_cache_source
                    ON thumbnail_cache(source_path, source_size, source_mtime_ns);
                """
            )

    @staticmethod
    def _cache_key(photo: PhotoRecord, max_size: tuple[int, int]) -> str:
        fingerprint = photo.fingerprint or photo.photo_id
        engine = photo.fingerprint_engine or "legacy"
        return f"{engine}_{fingerprint}_{int(max_size[0])}x{int(max_size[1])}".replace("/", "_")

    def data_uri(self, photo: PhotoRecord, max_size: tuple[int, int] = (420, 300)) -> str:
        source = Path(photo.file_path)
        if not source.is_file():
            return ""
        try:
            stat = source.stat()
        except OSError:
            return ""
        source_size = int(photo.file_size_bytes or stat.st_size)
        source_mtime_ns = int(photo.modified_ns or stat.st_mtime_ns)
        key = self._cache_key(photo, max_size)
        now = int(time.time())
        target = self.root / f"{key}.jpg"
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT thumbnail_path FROM thumbnail_cache WHERE cache_key=? AND source_size=? AND source_mtime_ns=?",
                    (key, source_size, source_mtime_ns),
                ).fetchone()
                if row:
                    cached = Path(row[0])
                    if cached.is_file():
                        conn.execute("UPDATE thumbnail_cache SET last_access=? WHERE cache_key=?", (now, key))
                        return "data:image/jpeg;base64," + base64.b64encode(cached.read_bytes()).decode("ascii")

            try:
                with Image.open(source) as image:
                    image = ImageOps.exif_transpose(image).convert("RGB")
                    image.thumbnail(max_size, Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    image.save(buf, format="JPEG", quality=82, optimize=True)
                    payload = buf.getvalue()
                    target.write_bytes(payload)
                    width, height = image.size
            except Exception:
                return ""

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO thumbnail_cache
                    (cache_key, source_path, source_size, source_mtime_ns, thumbnail_path,
                     thumbnail_size, width_px, height_px, created_at, last_access)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                      source_path=excluded.source_path,
                      source_size=excluded.source_size,
                      source_mtime_ns=excluded.source_mtime_ns,
                      thumbnail_path=excluded.thumbnail_path,
                      thumbnail_size=excluded.thumbnail_size,
                      width_px=excluded.width_px,
                      height_px=excluded.height_px,
                      last_access=excluded.last_access
                    """,
                    (key, str(source), source_size, source_mtime_ns, str(target), len(payload), width, height, now, now),
                )
            self.prune_if_due()
            return "data:image/jpeg;base64," + base64.b64encode(payload).decode("ascii")

    def prune_if_due(self, interval_seconds: float = 30.0) -> None:
        now = time.monotonic()
        if now - self._last_prune_monotonic < max(5.0, float(interval_seconds)):
            return
        self._last_prune_monotonic = now
        self.prune()

    def prune(self) -> None:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT cache_key, thumbnail_path, thumbnail_size FROM thumbnail_cache ORDER BY last_access DESC"
                ).fetchall()
                total = sum(int(row[2] or 0) for row in rows)
                keep = 0
                remove: list[tuple[str, str, int]] = []
                for row in rows:
                    if keep < self.max_entries and total <= self.max_bytes:
                        keep += 1
                        continue
                    remove.append((str(row[0]), str(row[1]), int(row[2] or 0)))
                    total -= int(row[2] or 0)
                for key, path, _ in remove:
                    try:
                        Path(path).unlink(missing_ok=True)
                    except Exception:
                        pass
                    conn.execute("DELETE FROM thumbnail_cache WHERE cache_key=?", (key,))


_CACHE: PhotoThumbnailCache | None = None


def photo_thumbnail_cache() -> PhotoThumbnailCache:
    global _CACHE
    if _CACHE is None:
        _CACHE = PhotoThumbnailCache()
    return _CACHE
