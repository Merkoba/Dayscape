"""Tests for Dayscape core logic, persistence, sync, and UI wiring."""

from __future__ import annotations

import os
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from dayscape.db import Database
from dayscape.models import Entry, relative_label
from dayscape.search import parse, search
from dayscape.stats import summarize


def test_entry_is_empty():
    assert Entry(date(2026, 1, 1), None, "").is_empty
    assert Entry(date(2026, 1, 1), None, "   \n").is_empty
    assert not Entry(date(2026, 1, 1), 5, "").is_empty
    assert not Entry(date(2026, 1, 1), None, "hello").is_empty


def test_entry_lines():
    e = Entry(date(2026, 1, 1), 5, "- hello\n* world\n  - sub\nplain")
    assert e.lines == ["hello", "world", "sub", "plain"]


def test_relative_label():
    today = date(2026, 10, 8)
    assert relative_label(today, today) == "Today"
    assert relative_label(today - timedelta(days=1), today) == "Yesterday"


def test_summarize():
    s = summarize([1, 2, None, 4])
    assert s.count == 3
    assert s.mean is not None and abs(s.mean - 2.333) < 0.01


def test_search_parse():
    q = parse("hello -world #tag score:5")
    assert "hello" in q.terms
    assert "world" in q.excludes
    assert "tag" in q.tags
    assert len(q.score_tests) == 1
    assert q.score_tests[0](5)
    assert not q.score_tests[0](4)


def test_search_edge_cases():
    # Empty quotes should not create a match-all term.
    assert parse('""').is_empty

    # Bare s10 / score1 should search text rather than acting as a score filter.
    q_text = parse("s10 score1")
    assert q_text.score_tests == []
    assert q_text.terms == ["s10", "score1"]

    # Valid score operators and ranges still work.
    for expr, good, bad in (
        ("s:8", 8, 7),
        ("score>=8", 9, 7),
        ("s<4", 3, 4),
        (">=7", 7, 6),
        ("score:3-5", 4, 6),
    ):
        q = parse(expr)
        assert len(q.score_tests) == 1
        assert q.score_tests[0](good)
        assert not q.score_tests[0](bad)

    entries = [Entry(date(2026, 1, 1), 8, "good day")]
    assert search(entries, "good", limit=0) == []


def test_database_bulk_save_is_atomic(tmp_path: Path):
    db = Database(tmp_path / "dayscape.db")
    try:
        with pytest.raises(ValueError, match="score must be 1-10"):
            db.bulk_save(
                [
                    Entry(date(2026, 1, 1), 7, "valid"),
                    Entry(date(2026, 1, 2), 99, "invalid"),
                ]
            )
        assert len(db) == 0
        assert db.get(date(2026, 1, 1)) is None
    finally:
        db.close()


def test_database_merge_from_keeps_latest(tmp_path: Path):
    local_db = Database(tmp_path / "local.db")
    remote_db = Database(tmp_path / "remote.db")
    try:
        local_db.save(date(2026, 1, 1), 6, "local older")
        local_db.save(date(2026, 1, 2), 8, "local only")
        remote_db.save(date(2026, 1, 1), 9, "remote newer")
        remote_db.save(date(2026, 1, 3), 5, "remote only")

        # Make remote's 2026-01-01 strictly newer than local's.
        local_db._conn.execute(
            "UPDATE entries SET updated_at = '2026-01-01 10:00:00' WHERE day = '2026-01-01'"
        )
        local_db._conn.commit()
        remote_db._conn.execute(
            "UPDATE entries SET updated_at = '2026-01-01 12:00:00' WHERE day = '2026-01-01'"
        )
        remote_db._conn.commit()
        remote_db.checkpoint()

        local_db.merge_from(tmp_path / "remote.db")
        assert local_db.get(date(2026, 1, 1)) == Entry(date(2026, 1, 1), 9, "remote newer")
        assert local_db.get(date(2026, 1, 2)) == Entry(date(2026, 1, 2), 8, "local only")
        assert local_db.get(date(2026, 1, 3)) == Entry(date(2026, 1, 3), 5, "remote only")
    finally:
        local_db.close()
        remote_db.close()


def test_tooltip_html_escapes_notes():
    from dayscape.widgets.year_view import tooltip_html

    rendered = tooltip_html(date(2026, 5, 1), 7, ["a < b & <tag>"])
    assert "<tag>" not in rendered
    assert "&lt;tag&gt;" in rendered
    assert "a &lt; b &amp;" in rendered


def test_qt_navigation_and_sync(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from dayscape.app import MainWindow
    from dayscape.store import Store
    from dayscape.sync import SyncManager

    app = QApplication.instance() or QApplication([])

    # Verify navigation switches views and future-only entries do not crash InsightsView.
    mem_db = Database(":memory:")
    mem_store = Store(mem_db)
    future = date.today() + timedelta(days=5)
    mem_store.save(future, 8, "future note")

    win = MainWindow(mem_store)
    win.insights_view._on_range(3)  # All time with only a future entry
    win._jump_to_month(2026, 3)
    assert win.stack.currentIndex() == 1
    assert win.nav.index() == 1
    win._jump_to_week(date(2026, 3, 2))
    assert win.stack.currentIndex() == 2
    assert win.nav.index() == 2
    win.year_view.weekdayClicked.emit(0, 2026)
    assert win.stack.currentIndex() == 5
    assert win.search_view.input.text() == "day:mon year:2026"
    win.close()

    # Verify Git Sync across two devices (fast-forward and diverged merge) without WAL commits.
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)

    dev_a = tmp_path / "dev_a"
    dev_b = tmp_path / "dev_b"
    db_a = Database(dev_a / "dayscape.db")
    db_b = Database(dev_b / "dayscape.db")
    store_a = Store(db_a)
    store_b = Store(db_b)
    sync_a = SyncManager(store_a, lambda: str(remote))
    sync_b = SyncManager(store_b, lambda: str(remote))

    def run_sync(mgr: SyncManager) -> tuple[bool, str]:
        loop = QEventLoop()
        result: list[tuple[bool, str]] = []

        def done(ok: bool, msg: str):
            result.append((ok, msg))
            loop.quit()

        mgr.syncFinished.connect(done)
        QTimer.singleShot(15000, loop.quit)
        mgr.sync_manual()
        loop.exec()
        mgr.syncFinished.disconnect(done)
        assert result, "sync timed out"
        return result[0]

    try:
        # Device A writes and syncs to empty bare remote.
        store_a.save(date(2026, 4, 1), 8, "from device A")
        ok, msg = run_sync(sync_a)
        assert ok, msg

        # Ensure WAL/SHM files were NOT committed to git.
        tracked = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=dev_a,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        assert "dayscape.db" in tracked
        assert not any(f.endswith(("-wal", "-shm")) for f in tracked)

        # Device B (empty) syncs and should receive Device A's entry via fast-forward/merge.
        ok, msg = run_sync(sync_b)
        assert ok, msg
        assert store_b.get(date(2026, 4, 1)) == Entry(date(2026, 4, 1), 8, "from device A")

        # Now diverge: both Device A and Device B make edits offline, then sync!
        store_a.save(date(2026, 4, 2), 9, "second from A")
        ok, msg = run_sync(sync_a)
        assert ok, msg

        store_b.save(date(2026, 4, 3), 7, "from device B")
        ok, msg = run_sync(sync_b)
        assert ok, msg
        assert store_b.get(date(2026, 4, 2)) == Entry(date(2026, 4, 2), 9, "second from A")
        assert store_b.get(date(2026, 4, 3)) == Entry(date(2026, 4, 3), 7, "from device B")

        # Device A syncs again and fast-forwards to get Device B's entry too.
        ok, msg = run_sync(sync_a)
        assert ok, msg
        assert store_a.get(date(2026, 4, 3)) == Entry(date(2026, 4, 3), 7, "from device B")
    finally:
        sync_a.shutdown()
        sync_b.shutdown()
        db_a.close()
        db_b.close()
        app.processEvents()
