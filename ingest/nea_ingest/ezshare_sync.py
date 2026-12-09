"""ez Share Wi-Fi SD card HTTP sync client for SEFAM Nea Auto.

Connects to an ez Share Wi-Fi SD card HTTP endpoint (default http://ezshare.card
or http://192.168.4.1), recursively downloads new or grown files beneath the
SEFAM directory tree (<modelcode>/<serial>/DATA_nnn/), and invokes the SEFAM
SD parser to ingest them into nea.sqlite.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .schema import DEFAULT_DB_PATH, DEFAULT_RAW_DIR
from .sefam_parser import ImportSummary, import_sefam_directory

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
        req = urllib.request.Request(url, headers={"User-Agent": "nea-reporter/0.1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _fetch_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "nea-reporter/0.1"})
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
            if target and target != remote_dir and len(target) > len(remote_dir):
                subdirs.append(target)
        elif "download?file=" in href:
            full_url = urllib.parse.urljoin(base_url.rstrip("/") + "/", href)
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            fname = Path(qs.get("file", [""])[0].replace("\\", "/")).name
            if fname:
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
    if not check_ezshare_reachable(base_url, timeout=min(timeout, 3.0)):
        return EzShareSyncResult(reachable=False, error=f"ez Share endpoint {base_url} not reachable")

    stage = Path(staging_dir) if staging_dir else (Path(raw_dir) / "_ezshare_cache")
    stage.mkdir(parents=True, exist_ok=True)

    downloaded = 0
    skipped = 0
    queue = ["A:"]
    visited: set[str] = set()

    try:
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            subdirs, files = _list_ezshare_dir(base_url, cur, timeout=timeout)
            rel_parts = [p for p in cur.replace("A:", "").replace("\\", "/").split("/") if p]
            local_dir = stage.joinpath(*rel_parts) if rel_parts else stage
            local_dir.mkdir(parents=True, exist_ok=True)

            for fname, dl_url in files:
                # Skip huge encrypted .RAM/.BKP only if already synced locally, otherwise download all SEFAM files
                local_file = local_dir / fname
                req = urllib.request.Request(dl_url, method="HEAD", headers={"User-Agent": "nea-reporter/0.1"})
                remote_size: int | None = None
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as head_resp:
                        cl = head_resp.headers.get("Content-Length")
                        if cl and cl.isdigit():
                            remote_size = int(cl)
                except (urllib.error.URLError, TimeoutError, OSError):
                    remote_size = None

                if local_file.exists() and remote_size is not None and local_file.stat().st_size == remote_size:
                    skipped += 1
                    continue

                get_req = urllib.request.Request(dl_url, headers={"User-Agent": "nea-reporter/0.1"})
                with urllib.request.urlopen(get_req, timeout=timeout) as resp:
                    local_file.write_bytes(resp.read())
                downloaded += 1

            for sub in subdirs:
                sub_name = sub.replace("\\", "/").rstrip("/").split("/")[-1]
                # Only recurse into SEFAM model/serial/DATA_* folders (skip System Volume Information etc.)
                if (
                    re.match(r"^\d+[A-Za-z]$", sub_name)
                    or re.match(r"^\d+$", sub_name)
                    or sub_name.upper().startswith("DATA_")
                ):
                    queue.append(sub)

        imp = import_sefam_directory(stage, db_path=db_path, raw_dir=raw_dir, source_type="ezshare")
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
