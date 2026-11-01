"""One writer, durable operation journals and conservative rollback."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
from uuid import uuid4

from .errors import Error, require
from .validation import copy_tree, fingerprint, signature, valid_name


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise Error(
            "RECOVERY_REQUIRED",
            "Invalid JSON; preserve the file and inspect it",
            4,
            path=str(path),
        ) from exc


def remove_path(path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def checkpoint(phase):
    """Test seam for killing a subprocess at durable transaction boundaries."""


class Store:
    def __init__(self, home):
        self.home = Path(home).expanduser().resolve()
        self.path = self.home / "state.json"
        self.skills = self.home / "skills"
        self.state = None

    @contextmanager
    def locked(self, bootstrap=False, allow_missing=False):
        # shortcut: one library lock; split only if contention becomes a measured problem.
        if bootstrap:
            self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        require(
            self.home.is_dir(), "NOT_INITIALIZED", "Run 'skills-admin init' first", 3
        )
        lock = self.home / "library.lock"
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        deadline = time.monotonic() + 5
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise Error("LOCKED", "Library is busy", 7)
                    time.sleep(0.05)
            self.state = self.load(optional=bootstrap or allow_missing)
            yield self
        finally:
            os.close(fd)

    def load(self, optional=False):
        if not self.path.exists():
            require(optional, "NOT_INITIALIZED", "Run 'skills-admin init' first", 3)
            return None
        state = read_json(self.path)
        require(
            isinstance(state, dict) and state.get("schema_version") == 1,
            "RECOVERY_REQUIRED",
            "Unsupported state schema; no data was reset",
            4,
        )
        require(
            isinstance(state.get("agents"), dict)
            and isinstance(state.get("skills"), dict)
            and isinstance(state.get("deployments"), list),
            "RECOVERY_REQUIRED",
            "Malformed library state",
            4,
        )
        require(
            all(valid_name(name) for name in state["skills"]),
            "RECOVERY_REQUIRED",
            "Invalid skill names in state",
            4,
        )
        return state

    def pending(self):
        result = []
        for path in sorted((self.home / "transactions").glob("*/journal.json")):
            if read_json(path).get("phase") == "pending":
                result.append(path)
        return result

    def ready(self):
        pending = self.pending()
        require(
            not pending,
            "RECOVERY_REQUIRED",
            "Interrupted operation; run doctor --recover --yes",
            4,
            journals=[str(p) for p in pending],
        )

    def commit(self, state, target=None, source=None, link=None):
        changes = (
            []
            if target is None
            else [{"target": target, "source": source, "link": link}]
        )
        backups = self.commit_batch(state, changes)
        return backups[0] if backups else None

    def commit_batch(self, state, changes):
        """Prepare every payload before replacing any target; caller holds the lock."""
        self.ready()
        operation = uuid4().hex
        directory = self.home / "transactions" / operation
        directory.mkdir(parents=True, mode=0o700)
        sync_directory(directory.parent)
        sync_directory(self.home)
        journal_path = directory / "journal.json"
        entries, targets = [], []
        for index, change in enumerate(changes):
            target = Path(change["target"]).absolute()
            require(
                not any(
                    target == old
                    or target.is_relative_to(old)
                    or old.is_relative_to(target)
                    for old in targets
                ),
                "TARGET_CONFLICT",
                "Transaction targets must not overlap",
                4,
                path=str(target),
            )
            targets.append(target)
            created = []
            parent = target.parent
            while not parent.exists():
                created.append(str(parent))
                parent = parent.parent
            link, source = change.get("link"), change.get("source")
            previous_signature = signature(target)
            next_signature = (
                "link:" + str(link)
                if link
                else "dir:" + fingerprint(source)
                if source
                else None
            )
            require(
                "expected_old_signature" not in change
                or previous_signature == change["expected_old_signature"],
                "LOCAL_CHANGES",
                "Target changed after review",
                4,
                path=str(target),
            )
            require(
                "expected_signature" not in change
                or next_signature == change["expected_signature"],
                "LOCAL_CHANGES",
                "Source changed after review",
                4,
                path=str(source),
            )
            entries.append(
                {
                    "target": str(target),
                    "old": str(
                        target.parent / f".skills-admin-{operation}-{index}-old"
                    ),
                    "stage": str(
                        target.parent / f".skills-admin-{operation}-{index}-new"
                    ),
                    "old_signature": previous_signature,
                    "new_signature": next_signature,
                    "created_parents": created,
                }
            )
        journal = {
            "phase": "pending",
            "operation": operation,
            "old_state": deepcopy(self.state),
            "new_state": state,
            "changes": entries,
        }
        atomic_json(journal_path, journal)
        checkpoint("after_journal")
        backups = []
        try:
            for entry, change in zip(entries, changes):
                target, stage = Path(entry["target"]), Path(entry["stage"])
                target.parent.mkdir(parents=True, exist_ok=True)
                for parent in reversed(entry["created_parents"]):
                    sync_directory(Path(parent).parent)
                if change.get("source"):
                    copy_tree(change["source"], stage)
                elif change.get("link"):
                    try:
                        stage.symlink_to(change["link"], target_is_directory=True)
                    except OSError as exc:
                        raise Error(
                            "SYMLINK_UNAVAILABLE",
                            "Cannot create symlink; no copy fallback is permitted",
                            5,
                            path=str(target),
                        ) from exc
                require(
                    signature(stage) == entry["new_signature"],
                    "LOCAL_CHANGES",
                    "Source changed while preparing files",
                    4,
                )
                if stage.is_dir() and not stage.is_symlink():
                    for base, _, _ in os.walk(stage, topdown=False):
                        sync_directory(base)
                sync_directory(target.parent)
            checkpoint("after_prepare")
            for entry in entries:
                target, old, stage = (
                    Path(entry[key]) for key in ("target", "old", "stage")
                )
                require(
                    signature(target) == entry["old_signature"],
                    "LOCAL_CHANGES",
                    "Target changed before replacement",
                    4,
                    path=str(target),
                )
                if entry["old_signature"] is not None:
                    os.replace(target, old)
                    sync_directory(target.parent)
                checkpoint("after_backup")
                if entry["new_signature"] is not None:
                    os.replace(stage, target)
                    sync_directory(target.parent)
                checkpoint("after_target")
            atomic_json(self.path, state)
            checkpoint("after_state")
            for index, entry in enumerate(entries):
                old = Path(entry["old"])
                if not old.exists() and not old.is_symlink():
                    continue
                backup = (
                    self.home
                    / "backups"
                    / operation
                    / ("original" if len(entries) == 1 else f"{index}-original")
                )
                backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if old.is_symlink():
                    backup.symlink_to(os.readlink(old))
                elif old.is_dir():
                    shutil.copytree(old, backup, symlinks=True)
                    for base, _, files in os.walk(backup, topdown=False):
                        for name in files:
                            with (Path(base) / name).open("rb") as stream:
                                os.fsync(stream.fileno())
                        sync_directory(base)
                else:
                    shutil.copy2(old, backup)
                sync_directory(backup.parent)
                backups.append(str(backup))
            journal["phase"] = "complete"
            atomic_json(journal_path, journal)
            self.state = state
        except Exception:
            self.rollback(journal_path)
            raise
        for entry in entries:
            remove_path(Path(entry["old"]))
            remove_path(Path(entry["stage"]))
        shutil.rmtree(directory)
        sync_directory(directory.parent)
        return backups

    def rollback(self, journal_path):
        journal = read_json(journal_path)
        if journal["phase"] != "pending":
            return
        current_state = read_json(self.path) if self.path.exists() else None
        require(
            current_state in (journal["old_state"], journal["new_state"]),
            "RECOVERY_REQUIRED",
            "State changed after interruption; inspect journal manually",
            4,
            journal=str(journal_path),
        )
        # Older releases journaled a single target; keep their recovery path intact.
        entries = journal.get("changes", [journal] if journal.get("target") else [])
        for entry in entries:
            target, old = Path(entry["target"]), Path(entry["old"])
            current, previous = signature(target), signature(old)
            require(
                current in (None, entry["old_signature"], entry["new_signature"]),
                "RECOVERY_REQUIRED",
                "Target changed after interruption; preserved all files and backups",
                4,
                path=str(target),
                backup=str(old),
            )
            require(
                previous in (None, entry["old_signature"]),
                "RECOVERY_REQUIRED",
                "Backup changed after interruption",
                4,
                backup=str(old),
            )
            require(
                previous is not None
                or entry["old_signature"] is None
                or current == entry["old_signature"],
                "RECOVERY_REQUIRED",
                "Original target is missing; inspect backup manually",
                4,
                backup=str(old),
            )
        for entry in reversed(entries):
            target, old, stage = (
                Path(entry[key]) for key in ("target", "old", "stage")
            )
            if signature(old) is not None:
                remove_path(target)
                os.replace(old, target)
                sync_directory(target.parent)
            elif entry["old_signature"] is None:
                remove_path(target)
            remove_path(stage)
        if journal["old_state"] is None:
            self.path.unlink(missing_ok=True)
            sync_directory(self.home)
        else:
            atomic_json(self.path, journal["old_state"])
        journal["phase"] = "rolled_back"
        atomic_json(journal_path, journal)
        self.state = journal["old_state"]
        parents = {parent for entry in entries for parent in entry["created_parents"]}
        for parent in sorted(
            parents, key=lambda value: len(Path(value).parts), reverse=True
        ):
            try:
                Path(parent).rmdir()
            except OSError:
                pass  # Keep nonempty directories created or populated by the user.
        shutil.rmtree(journal_path.parent)
        sync_directory(journal_path.parent.parent)

    def recover(self, dry_run=False):
        journals = self.pending()
        if not dry_run:
            for path in journals:
                self.rollback(path)
        return [
            {"type": "recover", "path": str(p), "reason": "interrupted operation"}
            for p in journals
        ]
