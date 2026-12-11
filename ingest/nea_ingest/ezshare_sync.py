"""ez Share Wi-Fi SD card HTTP sync client for SEFAM Nea Auto.

Connects to an ez Share Wi-Fi SD card HTTP endpoint (default http://ezshare.card
or http://192.168.4.1), recursively downloads new or grown files beneath the
SEFAM directory tree (<modelcode>/<serial>/DATA_nnn/), and invokes the SEFAM
SD parser to ingest them into nea.sqlite.
"""

from __future__ import annotations

import hashlib
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .schema import DEFAULT_DB_PATH, DEFAULT_RAW_DIR
from .sefam_parser import MODEL_RE, SERIAL_RE, ImportSummary, import_sefam_directory

DEFAULT_EZSHARE_URL = "http://ezshare.card"
HREF_RE = re.compile(r'href="([^"]+)"', re.IGNORECASE)


@dataclass
class EzShareSyncResult:
    reachable: bool
    files_downloaded: int = 0
    files_skipped: int = 0
    import_summary: ImportSummary | None = None
    error: str | None = None


def check_ezshare_reachable(base_url: str = DEFAULT_EZSHARE_URL, timeout: float = 3.0) -> bool:
    """Quick connectivity check for ez Share Wi-Fi SD HTTP server."""
    url = base_url.rstrip("/") + "/dir?dir=A:"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "nea-reporter/0.3"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _fetch_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "nea-reporter/0.3"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _list_ezshare_dir(base_url: str, remote_dir: str, timeout: float = 10.0) -> tuple[list[str], list[tuple[str, str]]]:
    """Parse ez Share HTML directory index into (subdirs, [(filename, download_url)])."""
    encoded = urllib.parse.quote(remote_dir, safe=":\\")
    html = _fetch_text(f"{base_url.rstrip('/')}/dir?dir={encoded}", timeout=timeout)
    subdirs: list[str] = []
    files: list[tuple[str, str]] = []

    for href in HREF_RE.findall(html):
        if "dir?dir=" in href:
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            target = qs.get("dir", [""])[0]
            # A directory link must name one direct child, never a path elsewhere.
            clean = target.replace("\\", "/").rstrip("/")
            parent, _, name = clean.rpartition("/")
            if parent == remote_dir.replace("\\", "/").rstrip("/") and (
                MODEL_RE.fullmatch(name) or SERIAL_RE.fullmatch(name)
                or re.fullmatch(r"DATA_\d+", name, re.I)
            ):
                subdirs.append(target)
        elif "download?file=" in href:
            full_url = urllib.parse.urljoin(base_url.rstrip("/") + "/", href)
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            fname = Path(qs.get("file", [""])[0].replace("\\", "/")).name
            target = urllib.parse.urlsplit(full_url)
            base = urllib.parse.urlsplit(base_url)
            if (target.scheme, target.netloc) != (base.scheme, base.netloc):
                continue
            if re.fullmatch(r"(?:DATA_\d+\.[A-Z0-9_]+|\d+\.(?:RAM|BKP))", fname, re.I):
                files.append((fname, full_url))
    return sorted(set(subdirs)), files


def sync_ezshare(
    base_url: str = DEFAULT_EZSHARE_URL,
    staging_dir: Path | str | None = None,
    db_path: Path | str = DEFAULT_DB_PATH,
    raw_dir: Path | str = DEFAULT_RAW_DIR,
    timeout: float = 10.0,
) -> EzShareSyncResult:
    """Pull SEFAM card files from an ez Share Wi-Fi SD card and ingest into nea.sqlite."""
    try:
        base = urllib.parse.urlsplit(base_url)
        if base.scheme not in ("http", "https") or not base.hostname:
            raise ValueError
        _ = base.port
    except ValueError:
        return EzShareSyncResult(reachable=False, error="Enter the HTTP address of the Wi-Fi card.")
    if not check_ezshare_reachable(base_url, timeout=min(timeout, 3.0)):
        return EzShareSyncResult(reachable=False, error=f"ez Share endpoint {base_url} not reachable")

    stage = Path(staging_dir) if staging_dir else (Path(raw_dir) / "_ezshare_cache")
    stage.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    skipped = 0
    queue = ["A:"]
    sources: set[Path] = set()
    to_cache: list[tuple[Path, Path]] = []
    visited: set[str] = set()

    try:
        # Only pass files listed in this sync to the parser. Earlier cards and
        # removed files can still be in the local download cache.
        with tempfile.TemporaryDirectory(dir=stage) as mirror:
            while queue:
                cur = queue.pop(0)
                if cur in visited:
                    continue
                visited.add(cur)
                subdirs, files = _list_ezshare_dir(base_url, cur, timeout=timeout)
                parts = cur[2:].replace("\\", "/").strip("/").split("/") if cur != "A:" else []
                folder = Path(mirror).joinpath(*parts)
                if len(parts) < 3 and not folder.name.upper().startswith("DATA_"):
                    queue.extend(subdirs)
                folder.mkdir(parents=True, exist_ok=True)
                cache = stage.joinpath(*parts)
                # Re-read manifests and logs, including same-length changes. A
                # reused DATA_nnn slot must never pick up the prior night's signals.
                files.sort(key=lambda pair: not pair[0].upper().endswith(".INI"))
                for fname, dl_url in files:
                    name = fname.upper()
                    if folder.name.upper().startswith("DATA_"):
                        if not name.startswith(folder.name.upper() + "."):
                            continue
                    elif not name.endswith((".RAM", ".BKP")):
                        continue
                    cached = cache / name
                    dest = folder / name
                    if dest.exists():
                        continue
                    if not name.endswith((".INI", ".LOG")) and cached.is_file():
                        req = urllib.request.Request(dl_url, method="HEAD")
                        try:
                            with urllib.request.urlopen(req, timeout=timeout) as response:
                                size = response.headers.get("Content-Length")
                            if size and size.isdigit() and int(size) == cached.stat().st_size:
                                dest.hardlink_to(cached)
                                skipped += 1
                                continue
                        except (urllib.error.URLError, TimeoutError, OSError):
                            pass
                    with urllib.request.urlopen(dl_url, timeout=timeout) as response:
                        data = response.read()
                    dest.write_bytes(data)
                    downloaded += 1
                    if name.endswith(".INI"):
                        sources.add(folder.parent)
                        cache = cache / hashlib.sha256(data).hexdigest()
                    elif not name.endswith(".LOG"):
                        to_cache.append((dest, cached))

            if len(sources) != 1:
                raise ValueError("Choose a Wi-Fi card containing recordings from one device.")
            imp = import_sefam_directory(sources.pop(), db_path=db_path, raw_dir=raw_dir, source_type="ezshare")
            # A damaged signal can be repaired on the card without a length
            # change. Only publish verified copies, after the import commits.
            for dest, cached in to_cache:
                if dest.parent.name not in imp.verified_dirs and dest.suffix not in (".RAM", ".BKP"):
                    continue
                try:
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    dest.replace(cached)
                except OSError:
                    imp.warnings.append("Card imported. Could not cache all files for the next sync.")
                    break
        return EzShareSyncResult(
            reachable=True,
            files_downloaded=downloaded,
            files_skipped=skipped,
            import_summary=imp,
        )
    except Exception as exc:  # noqa: BLE001
        return EzShareSyncResult(
            reachable=True,
            files_downloaded=downloaded,
            files_skipped=skipped,
            error=str(exc),
        )
