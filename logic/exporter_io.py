# language: Python 3.14, file: exporter_io.py, target: Parse FM27-Exporter and FM-View-Exporter HTML/CSV files
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

_UID_HEADERS = ("unique id", "unique_id", "uniqueid", "uid", "id")


class _TableParser(HTMLParser):
    """Minimal stdlib HTML table extractor for FM24/FM27 exported tables."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _flush_cell(self) -> None:
        if self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._row is not None:
            if any(cell != "" for cell in self._row):
                self.rows.append(self._row)
            self._row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "tr":
            self._flush_row()
            self._row = []
        elif t in ("td", "th") and self._row is not None:
            self._flush_cell()
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th"):
            self._flush_cell()
        elif t in ("tr", "table"):
            self._flush_row()

    def close(self) -> None:
        super().close()
        self._flush_row()


@dataclass(frozen=True, slots=True)
class ExportedFilter:
    """UIDs and optional extra columns loaded from an in-game FM27 export."""

    source_path: Path
    uids: set[int]
    rows_by_uid: dict[int, dict[str, str]]
    headers: list[str]


def _read_text_with_fallback(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def _find_uid_column(headers: list[str]) -> int:
    normalized = [re.sub(r"\s+", " ", h.strip().lower()) for h in headers]
    for candidate in _UID_HEADERS:
        if candidate in normalized:
            return normalized.index(candidate)
    raise ValueError(
        f"No UID / Unique ID column found in export headers: {headers!r}. "
        "Include 'UID' or 'Unique ID' in your FM27 table view before pressing F8/F9."
    )


_NON_DIGITS_RE = re.compile(r"[^0-9]+")


def _parse_uid(raw: str) -> int | None:
    s = raw.strip()
    if not s:
        return None
    if s.isascii() and s.isdigit():
        return int(s)
    digits = _NON_DIGITS_RE.sub("", s)
    return int(digits) if digits else None


def parse_export_text(text: str, ext: str, source_label: str = "export") -> ExportedFilter:
    """Parse UIDs and row metadata from CSV or HTML export text."""
    ext = ext.lower()
    if ext in (".html", ".htm"):
        parser = _TableParser()
        parser.feed(text)
        parser.close()
        rows = parser.rows
        if len(rows) < 2:
            raise ValueError(f"HTML export contains no data rows: {source_label}")
        headers = rows[0]
        data_rows = rows[1:]
    else:
        first_line = next((ln for ln in text.splitlines() if ln.strip()), "")
        delim = ";" if first_line.count(";") > first_line.count(",") else (
            "\t" if first_line.count("\t") > first_line.count(",") else ","
        )
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim)
        first = None
        for cand in reader:
            if any(cell.strip() for cell in cand):
                first = cand
                break
        if first is None:
            raise ValueError(f"CSV export contains no data rows: {source_label}")
        headers = [h.strip() for h in first]
        data_rows = [row for row in reader if any(cell.strip() for cell in row)]
        if not data_rows:
            raise ValueError(f"CSV export contains no data rows: {source_label}")

    uid_idx = _find_uid_column(headers)
    uids: set[int] = set()
    rows_by_uid: dict[int, dict[str, str]] = {}
    has_extra_cols = len(headers) > 1
    n_headers = len(headers)

    for row in data_rows:
        if uid_idx >= len(row):
            continue
        uid = _parse_uid(row[uid_idx])
        if uid is None:
            continue
        uids.add(uid)
        if has_extra_cols:
            rlen = len(row)
            rows_by_uid[uid] = {
                headers[i]: (row[i].strip() if i < rlen else "")
                for i in range(n_headers)
            }

    return ExportedFilter(
        source_path=Path(source_label),
        uids=uids,
        rows_by_uid=rows_by_uid,
        headers=headers,
    )


def load_export(path: Path) -> ExportedFilter:
    """Load UIDs and row metadata from an FM27 Exporter / FM-View-Exporter CSV or HTML file."""
    text = _read_text_with_fallback(path)
    return parse_export_text(text, path.suffix, str(path))


def merge_exports(exports: list[ExportedFilter], label: str | None = None) -> ExportedFilter:
    """Combine multiple exported filters (e.g. <10k search slices) into one deduplicated UID union."""
    if len(exports) == 1:
        return exports[0]
    uids: set[int] = set()
    rows_by_uid: dict[int, dict[str, str]] = {}
    headers: list[str] = []
    seen_headers: set[str] = set()
    for exp in exports:
        uids.update(exp.uids)
        for uid, row in exp.rows_by_uid.items():
            existing = rows_by_uid.get(uid)
            if existing is None:
                rows_by_uid[uid] = dict(row)
            else:
                for k, v in row.items():
                    if k not in existing or (not existing[k] and v):
                        existing[k] = v
        for h in exp.headers:
            if h not in seen_headers:
                seen_headers.add(h)
                headers.append(h)
    name = label or f"Merged {len(exports)} exports"
    return ExportedFilter(
        source_path=Path(name),
        uids=uids,
        rows_by_uid=rows_by_uid,
        headers=headers,
    )


def player_export_id(player: object) -> int:
    """Return canonical FM Unique ID (matching in-game Unique ID column without save-uid collisions)."""
    uid = getattr(player, "unique_id", None)
    if uid is not None:
        return int(uid)
    return int(getattr(player, "uid"))


def find_latest_export(exports_dir: Path) -> Path | None:
    """Return newest CSV or HTML file in the FM27 exports directory, if any."""
    if not exports_dir.is_dir():
        return None
    best_path: Path | None = None
    best_mtime = -1.0
    try:
        entries = list(exports_dir.iterdir())
    except OSError:
        return None
    for p in entries:
        if p.suffix.lower() not in (".csv", ".html", ".htm"):
            continue
        try:
            if not p.is_file():
                continue
            mt = p.stat().st_mtime
        except OSError:
            continue
        if best_path is None or mt > best_mtime:
            best_path = p
            best_mtime = mt
    return best_path

