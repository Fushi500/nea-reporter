"""Stage local browser imports, including the many small files on a Néa card."""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import HTTPException
from starlette.datastructures import FormData, UploadFile

from .access_lite_importer import import_access_lite_report
from .sefam_ble import import_ble_dump
from .sefam_parser import import_sefam_directory

# Each full-resolution night can have more than a dozen channel files.
MAX_FILES = 20_000
MAX_BYTES = 2 * 1024**3


class _Staging:
    def __init__(self, root: Path):
        self.root = root
        self.bytes_left = MAX_BYTES
        self.paths: list[Path] = []

    def store(self, name: str, stream: BinaryIO, size: int | None, archive: bool = False) -> None:
        parts = [p for p in name.replace("\\", "/").split("/") if p and p != "."]
        if not parts or ".." in parts or "\x00" in name:
            raise HTTPException(422, "Invalid file path. Select the SD folder again.")
        if any(p.startswith(".") or p == "__MACOSX" for p in parts):
            return
        if len(self.paths) >= MAX_FILES or (size or 0) > self.bytes_left:
            raise HTTPException(413, "Import too large. Select fewer nights at a time.")
        path = self.root.joinpath(*parts)
        if path.exists():
            raise HTTPException(422, f"Two files share the name {path.name}. Import them separately.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            while chunk := stream.read(1024 * 1024):
                self.bytes_left -= len(chunk)
                if self.bytes_left < 0:
                    raise HTTPException(413, "Import exceeds 2 GB. Select fewer nights at a time.")
                out.write(chunk)
        self.paths.append(path)
        if path.suffix.lower() == ".zip" and not archive:
            with zipfile.ZipFile(path) as zip_file:
                for member in zip_file.infolist():
                    if member.is_dir():
                        continue
                    if member.flag_bits & 1:
                        raise HTTPException(422, "Extract the password-protected ZIP before importing.")
                    with zip_file.open(member) as content:
                        self.store(f"_archive_{path.name}/{member.filename}", content, member.file_size, True)

    def sd_root(self, headers: list[Path]) -> Path:
        parents = {p.parent.parent if p.parent.name.upper() == p.stem.upper() else p.parent for p in headers}
        if len(parents) != 1:
            raise HTTPException(422, "Select a single SD card or device folder at a time.")
        root = parents.pop()
        # A browser can flatten the DATA_nnn folders when several files are selected.
        for path in self.paths:
            if path.parent == root and re.fullmatch(r"DATA_\d+", path.stem, re.I):
                folder = root / path.stem.upper()
                folder.mkdir(exist_ok=True)
                dest = folder / path.name.upper()
                if dest.exists():
                    raise HTTPException(422, "Duplicate SD data. Import each folder separately.")
                shutil.move(path, dest)
        return root


def import_upload(form: FormData, db_path: Path, raw_dir: Path) -> dict[str, Any]:
    files = form.getlist("files")
    names = form.getlist("relative_paths")
    if not files or any(not isinstance(item, UploadFile) for item in files):
        raise HTTPException(400, "Select a file or folder to import.")
    with tempfile.TemporaryDirectory(prefix="nea_upload_") as tmp:
        stage = _Staging(Path(tmp))
        try:
            for i, item in enumerate(files):
                rel = names[i] if i < len(names) else ""
                stage.store(str(rel or item.filename or f"file_{i}"), item.file, item.size)
        except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError) as exc:
            raise HTTPException(422, "Unreadable ZIP. Extract the archive and select its folder.") from exc
        except (FileExistsError, NotADirectoryError, ValueError) as exc:
            raise HTTPException(422, "Invalid upload paths. Select one folder at a time.") from exc

        headers = [p for p in stage.paths if re.fullmatch(r"DATA_\d+\.INI", p.name, re.I)]
        if headers:
            import_root = stage.sd_root(headers)
            try:
                imp = import_sefam_directory(import_root, db_path=db_path, raw_dir=raw_dir)
            except Exception as exc:
                raise HTTPException(422, f"Could not read the SD card. {exc}") from exc
            return {
                "kind": "sd_card",
                "device_serial": imp.device_serial,
                "model": imp.model,
                "sessions_added": imp.sessions_added,
                "sessions_updated": imp.sessions_updated,
                "sessions_skipped": imp.sessions_skipped,
                "sleep_dates": imp.sleep_dates,
                "warnings": imp.warnings[:10],
            }

        reports = [p for p in stage.paths if p.suffix.lower() in (".pdf", ".csv", ".txt")]
        dumps = [p for p in stage.paths if p.suffix.lower() == ".json"]
        if not reports and not dumps:
            raise HTTPException(422, "Choose a Néa SD folder, ZIP, Access Lite report or Bluetooth JSON.")
        if reports and dumps:
            raise HTTPException(422, "Import Bluetooth archives separately from Access Lite reports.")
        added = updated = skipped = 0
        dates: set[str] = set()
        warnings: list[str] = []
        serial = ""
        for path in dumps or reports:
            try:
                if dumps:
                    sync = import_ble_dump(path, db_path=db_path, raw_dir=raw_dir)
                    added += sync.sessions_added
                    updated += sync.sessions_updated
                    skipped += sync.sessions_skipped
                    dates.update(sync.sleep_dates)
                    warnings.extend(sync.warnings)
                    serial = sync.device.serial or serial
                else:
                    report = import_access_lite_report(path, db_path=db_path, raw_dir=raw_dir)
                    added += report.rows_imported
                    updated += report.rows_updated
                    skipped += report.rows_skipped
                    dates.update(report.sleep_dates)
                    warnings.extend(f"{path.name} · {w}" for w in report.warnings)
            except Exception as exc:
                # Earlier files may have committed. Return their counts even on partial success.
                warnings.append(f"Could not read {path.name}. {exc}")

        if not (added or updated or skipped):
            reason = warnings[0] if warnings else "No readable records found in the selected files."
            raise HTTPException(422, reason)
        return {
            "kind": "ble_dump" if dumps else "access_lite",
            "device_serial": serial,
            "model": "Néa Auto",
            "files_processed": len(dumps or reports),
            "sessions_added": added,
            "sessions_updated": updated,
            "sessions_skipped": skipped,
            "sleep_dates": sorted(dates),
            "warnings": warnings[:10],
        }
