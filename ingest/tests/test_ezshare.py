"""Synthetic Wi-Fi card directory responses. No network or physical card needed."""

import io
import urllib.parse
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nea_ingest.ezshare_sync import sync_ezshare
from nea_ingest.fixture_generator import generate_synthetic_nea_card
from nea_ingest.schema import get_connection


class Response(io.BytesIO):
    status = 200

    @property
    def headers(self):
        return {"Content-Length": str(len(self.getvalue()))}


def test_sync_tracks_the_current_card_and_reused_directory(tmp_path: Path):
    card = tmp_path / "card"
    db, raw = tmp_path / "test.sqlite", tmp_path / "raw"

    def fake_card(request, timeout):
        url = urllib.parse.urlsplit(request if isinstance(request, str) else request.full_url)
        assert url.netloc == "ezshare.card"
        query = urllib.parse.parse_qs(url.query)
        key = "dir" if url.path == "/dir" else "file"
        requested = query[key][0].replace("\\", "/").removeprefix("A:").strip("/")
        assert ".." not in requested
        path = card / requested
        if key == "file":
            return Response(path.read_bytes())
        links = ['<a href="dir?dir=A:/../1265R">unrelated</a>',
                 '<a href="http://other/download?file=A:/DATA_000.LOG">unrelated</a>']
        for child in path.iterdir():
            prefix = "dir?dir=" if child.is_dir() else "download?file="
            remote = "A:\\" + str(child.relative_to(card)).replace("/", "\\")
            links.append(f'<a href="{prefix}{urllib.parse.quote(remote)}">{child.name}</a>')
        return Response("".join(links).encode())

    def sync():
        result = sync_ezshare(db_path=db, raw_dir=raw)
        assert result.reachable and not result.error and result.import_summary
        return result

    with patch("nea_ingest.ezshare_sync.urllib.request.urlopen", fake_card):
        for day in [9, 10]:
            generate_synthetic_nea_card(card, nights=1, duration_scale=0.01,
                                        base_end_date=datetime(2026, 12, day, 7))
            if day == 9:
                pressure = card / "1265R" / "00482917" / "DATA_000" / "DATA_000.PRE"
                valid = pressure.read_bytes()
                damaged = bytearray(valid)
                damaged[71] ^= 1
                pressure.write_bytes(damaged)
                initial = sync().import_summary
                assert initial.sessions_added == 1 and any("checksum" in w for w in initial.warnings)
                pressure.write_bytes(valid)
                fixed = sync().import_summary
                assert fixed.sessions_updated == 1 and not any("checksum" in w for w in fixed.warnings)
                with get_connection(db) as conn:
                    assert conn.execute("SELECT pressure_p95 FROM sessions").fetchone()[0] is not None
            else:
                assert sync().import_summary.sessions_added == 1
            again = sync()
            assert again.files_skipped > 2 and again.import_summary.sessions_skipped == 1
        with get_connection(db) as conn:
            dates = [r[0] for r in conn.execute("SELECT sleep_date FROM daily_summaries ORDER BY sleep_date")]
        assert dates == ["2026-12-08", "2026-12-09"]
        # An empty card is not a request to import stale files from the cache.
        card = tmp_path / "empty"
        card.mkdir()
        result = sync_ezshare(db_path=db, raw_dir=raw)
        assert result.error and not result.import_summary
