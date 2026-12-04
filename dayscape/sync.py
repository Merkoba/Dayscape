"""Git backup and sync functionality."""

from __future__ import annotations

import sqlite3
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from dayscape.store import Store

GITIGNORE_ENTRIES = ("*.db-wal", "*.db-shm", "*.db-journal", "*.sync-tmp")


class SyncManager(QObject):
    syncStarted = Signal()
    syncFinished = Signal(bool, str)  # success, message
    _remoteReady = Signal(str, str, str)  # mode, branch, temp_path
    _workerDone = Signal(bool, str)

    def __init__(
        self,
        store: Store,
        get_url_cb: Callable[[], str],
        before_sync_cb: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self.store = store
        self.db_path = store.db.path
        self.db_dir = self.db_path.parent
        self.get_url_cb = get_url_cb
        self.before_sync_cb = before_sync_cb

        self._busy = False
        self._pending_backup = False
        self._active_thread: threading.Thread | None = None

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self._run_backup_async)

        self._remoteReady.connect(self._on_remote_ready)
        self._workerDone.connect(self._on_worker_done)

    def is_busy(self) -> bool:
        return self._busy

    def schedule_backup(self) -> None:
        if self._busy:
            self._pending_backup = True
            return
        self.timer.start()

    def shutdown(self) -> None:
        """Stop pending backup timers and wait briefly for any running git process."""
        self.timer.stop()
        self._pending_backup = False
        thread = self._active_thread
        if thread and thread.is_alive():
            thread.join(timeout=3.0)

    def _prepare_db(self) -> None:
        """Flush editor edits and checkpoint SQLite WAL on the main thread."""
        if self.before_sync_cb:
            self.before_sync_cb()
        self.store.db.checkpoint()

    def _start_thread(self, target: Callable[..., None], *args: object) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._active_thread = thread
        thread.start()

    def _run_backup_async(self) -> None:
        if self._busy:
            self._pending_backup = True
            return
        url = self.get_url_cb().strip()
        if not url:
            return
        self._busy = True
        self._pending_backup = False
        self.syncStarted.emit()
        self._prepare_db()
        self._start_thread(self._backup_worker, url)

    def sync_manual(self) -> None:
        if self._busy:
            return
        url = self.get_url_cb().strip()
        if not url:
            self.syncFinished.emit(False, "No repository URL configured.")
            return
        self.timer.stop()
        self._busy = True
        self._pending_backup = False
        self.syncStarted.emit()
        self._prepare_db()
        self._start_thread(self._sync_fetch_worker, url)

    def _on_worker_done(self, ok: bool, msg: str) -> None:
        self._busy = False
        self._active_thread = None
        self.syncFinished.emit(ok, msg)
        if self._pending_backup:
            self._pending_backup = False
            self.timer.start()

    def _run_git(self, *args: str) -> tuple[bool, str]:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=self.db_dir,
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
            return True, result.stdout.strip()
        except subprocess.CalledProcessError as e:
            err = "\n".join(part for part in ((e.stderr or "").strip(), (e.stdout or "").strip()) if part)
            return False, err or str(e)
        except subprocess.TimeoutExpired as e:
            msg = (
                f"Command timed out after {e.timeout}s. If using SSH, ensure your key doesn't "
                "require a passphrase prompt, or use a credential helper."
            )
            return False, msg
        except OSError as e:
            return False, str(e)

    def _ensure_gitignore(self) -> None:
        gi = self.db_dir / ".gitignore"
        existing = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
        missing = [line for line in GITIGNORE_ENTRIES if line not in existing]
        if missing:
            lines = [*existing, *missing]
            gi.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _current_branch(self) -> str:
        ok, branch = self._run_git("symbolic-ref", "--short", "HEAD")
        return branch if ok and branch else "main"

    def _init_repo_if_needed(self, url: str) -> tuple[bool, str, str]:
        is_repo, _ = self._run_git("rev-parse", "--is-inside-work-tree")
        if not is_repo:
            ok, err = self._run_git("init")
            if not ok:
                return False, "main", err
            self._run_git("branch", "-M", "main")

        has_remote, remotes = self._run_git("remote")
        remote_names = remotes.splitlines() if has_remote else []
        if "origin" not in remote_names:
            ok, err = self._run_git("remote", "add", "origin", url)
        else:
            ok, err = self._run_git("remote", "set-url", "origin", url)
        if not ok:
            return False, self._current_branch(), err
        return True, self._current_branch(), ""

    def _commit_prefix(self) -> list[str]:
        """Provide a fallback git identity only if none is configured."""
        prefix: list[str] = []
        has_name, name = self._run_git("config", "user.name")
        has_email, email = self._run_git("config", "user.email")
        if not (has_name and name):
            prefix.extend(["-c", "user.name=Dayscape"])
        if not (has_email and email):
            prefix.extend(["-c", "user.email=dayscape@local"])
        return prefix

    def _stage_and_commit(self, message: str) -> tuple[bool, str]:
        self._ensure_gitignore()
        # Untrack any WAL/SHM sidecar files committed by older versions.
        self._run_git(
            "rm",
            "--cached",
            "--ignore-unmatch",
            f"{self.db_path.name}-wal",
            f"{self.db_path.name}-shm",
            f"{self.db_path.name}-journal",
        )
        files = [name for name in (self.db_path.name, ".gitignore") if (self.db_dir / name).exists()]
        if files:
            ok, err = self._run_git("add", "--", *files)
            if not ok:
                return False, f"Stage failed: {err}"

        # Commit only if there are staged changes (diff --cached --quiet exits 0 when clean).
        has_head, _ = self._run_git("rev-parse", "--verify", "HEAD")
        if has_head:
            clean, _ = self._run_git("diff", "--cached", "--quiet")
            if clean:
                return True, ""
        elif not files:
            return True, ""

        ok, err = self._run_git(*self._commit_prefix(), "commit", "-m", message)
        if not ok:
            return False, f"Commit failed: {err}"
        return True, ""

    def _extract_remote_db(self, branch: str) -> str:
        """Extract the remote DB blob to a temp file without touching the open DB."""
        tmp = self.db_dir / f"{self.db_path.name}.sync-tmp"
        try:
            proc = subprocess.run(
                ["git", "show", f"origin/{branch}:{self.db_path.name}"],
                cwd=self.db_dir,
                capture_output=True,
                check=True,
                timeout=20,
            )
            tmp.write_bytes(proc.stdout)
            return str(tmp)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            return ""

    def _backup_worker(self, url: str) -> None:
        ok, branch, err = self._init_repo_if_needed(url)
        if not ok:
            self._workerDone.emit(False, f"Repository setup failed: {err}")
            return

        ok, err = self._stage_and_commit("Auto backup")
        if not ok:
            self._workerDone.emit(False, err)
            return

        has_head, _ = self._run_git("rev-parse", "--verify", "HEAD")
        if not has_head:
            self._workerDone.emit(True, "Nothing to back up yet.")
            return

        ok, err = self._run_git("push", "-u", "origin", branch)
        if ok:
            self._workerDone.emit(True, "Backup successful.")
        else:
            self._workerDone.emit(False, f"Push failed: {err}")

    def _sync_fetch_worker(self, url: str) -> None:
        ok, branch, err = self._init_repo_if_needed(url)
        if not ok:
            self._workerDone.emit(False, f"Repository setup failed: {err}")
            return

        ok, err = self._stage_and_commit("Auto commit before sync")
        if not ok:
            self._workerDone.emit(False, err)
            return

        ok, err = self._run_git("fetch", "origin")
        if not ok:
            self._workerDone.emit(False, f"Fetch failed: {err}")
            return

        remote_exists, _ = self._run_git("rev-parse", "--verify", f"refs/remotes/origin/{branch}")
        has_head, _ = self._run_git("rev-parse", "--verify", "HEAD")

        if not remote_exists:
            if not has_head:
                self._workerDone.emit(True, "Nothing to sync yet.")
                return
            ok, err = self._run_git("push", "-u", "origin", branch)
            msg = "Sync successful — pushed initial journal." if ok else f"Sync (push) failed: {err}"
            self._workerDone.emit(ok, msg)
            return

        if not has_head:
            self._remoteReady.emit("checkout", branch, "")
            return

        ok, counts = self._run_git("rev-list", "--left-right", "--count", f"HEAD...origin/{branch}")
        if not ok:
            self._workerDone.emit(False, f"Sync failed: {counts}")
            return

        parts = counts.split()
        ahead, behind = (int(parts[0]), int(parts[1])) if len(parts) == 2 else (0, 0)

        if behind == 0:
            if ahead == 0:
                self._workerDone.emit(True, "Already up to date.")
                return
            ok, err = self._run_git("push", "-u", "origin", branch)
            msg = "Sync successful — pushed local changes." if ok else f"Sync (push) failed: {err}"
            self._workerDone.emit(ok, msg)
            return

        if ahead == 0:
            self._remoteReady.emit("ff", branch, "")
            return

        # Diverged histories: extract remote DB for row-level merge on the main thread.
        tmp_path = self._extract_remote_db(branch)
        self._remoteReady.emit("merge", branch, tmp_path)

    def _on_remote_ready(self, mode: str, branch: str, temp_path: str) -> None:
        """Apply remote DB changes safely on the main thread."""
        self._prepare_db()

        if mode in ("ff", "checkout"):
            self.store.db.close()
            try:
                if mode == "ff":
                    ok, err = self._run_git("merge", "--ff-only", f"origin/{branch}")
                else:
                    ok, err = self._run_git("checkout", "-B", branch, f"origin/{branch}")
            finally:
                self.store.reload()
            if ok:
                self._on_worker_done(True, "Sync successful — loaded remote changes.")
            else:
                self._on_worker_done(False, f"Sync failed: {err}")
            return

        # Merge mode: combine remote entries into the live DB, then commit & push on top of origin.
        if temp_path:
            tmp = Path(temp_path)
            try:
                self.store.db.merge_from(tmp)
                self.store.db.checkpoint()
                self.store.changed.emit(None)
            except sqlite3.Error as e:
                self._on_worker_done(False, f"Failed to merge remote database: {e}")
                return
            finally:
                tmp.unlink(missing_ok=True)

        self._start_thread(self._finish_merge_push_worker, branch)

    def _finish_merge_push_worker(self, branch: str) -> None:
        # Move HEAD and index to origin/<branch> while keeping merged dayscape.db in working tree.
        ok, err = self._run_git("reset", "--mixed", f"origin/{branch}")
        if not ok:
            self._workerDone.emit(False, f"Sync reset failed: {err}")
            return

        ok, err = self._stage_and_commit("Sync merge")
        if not ok:
            self._workerDone.emit(False, err)
            return

        ok, err = self._run_git("push", "-u", "origin", branch)
        if ok:
            self._workerDone.emit(True, "Sync successful — merged local and remote changes.")
        else:
            self._workerDone.emit(False, f"Sync (push) failed: {err}")
