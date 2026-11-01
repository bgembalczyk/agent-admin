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
        """The caller holds locked(); each operation changes at most one target."""
        self.ready()
        operation = uuid4().hex
        directory = self.home / "transactions" / operation
        directory.mkdir(parents=True, mode=0o700)
        sync_directory(directory.parent)
        sync_directory(self.home)
        journal_path = directory / "journal.json"
        old = stage = None
        created = []
        if target is not None:
            target = Path(target).absolute()
            old = target.parent / f".skills-admin-{operation}-old"
            stage = target.parent / f".skills-admin-{operation}-new"
            parent = target.parent
            while not parent.exists():
                created.append(str(parent))
                parent = parent.parent
        journal = {
            "phase": "pending",
            "operation": operation,
            "old_state": deepcopy(self.state),
            "new_state": state,
            "target": str(target) if target is not None else None,
            "old": str(old) if old else None,
            "stage": str(stage) if stage else None,
            "old_signature": signature(target) if target is not None else None,
            "new_signature": ("link:" + str(link))
            if link
            else ("dir:" + fingerprint(source))
            if source
            else None,
            "created_parents": created,
        }
        atomic_json(journal_path, journal)
        checkpoint("after_journal")
        backup = None
        try:
            if target is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                for parent in reversed(created):
                    sync_directory(Path(parent).parent)
                if source:
                    copy_tree(source, stage)
                elif link:
                    try:
                        stage.symlink_to(link, target_is_directory=True)
                    except OSError as exc:
                        raise Error(
                            "SYMLINK_UNAVAILABLE",
                            "Cannot create symlink; use --mode copy",
                            5,
                            path=str(target),
                        ) from exc
                require(
                    signature(stage) == journal["new_signature"],
                    "LOCAL_CHANGES",
                    "Source changed while preparing files",
                    4,
                )
                if stage.is_dir() and not stage.is_symlink():
                    for base, _, _ in os.walk(stage, topdown=False):
                        sync_directory(base)
                sync_directory(target.parent)
                require(
                    signature(target) == journal["old_signature"],
                    "LOCAL_CHANGES",
                    "Target changed before replacement",
                    4,
                    path=str(target),
                )
                if journal["old_signature"] is not None:
                    os.replace(target, old)
                    sync_directory(target.parent)
                checkpoint("after_backup")
                if journal["new_signature"] is not None:
                    os.replace(stage, target)
                    sync_directory(target.parent)
                checkpoint("after_target")
            atomic_json(self.path, state)
            checkpoint("after_state")
            if old and (old.exists() or old.is_symlink()):
                backup = self.home / "backups" / operation / "original"
                backup.parent.mkdir(parents=True, mode=0o700)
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
            journal["phase"] = "complete"
            atomic_json(journal_path, journal)
            self.state = state
        except Exception:
            self.rollback(journal_path)
            raise
        if old:
            remove_path(old)
        if stage:
            remove_path(stage)
        shutil.rmtree(directory)
        sync_directory(directory.parent)
        return str(backup) if backup else None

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
        if journal["target"]:
            target, old, stage = (
                Path(journal[key]) for key in ("target", "old", "stage")
            )
            current = signature(target)
            previous = signature(old)
            require(
                current in (None, journal["old_signature"], journal["new_signature"]),
                "RECOVERY_REQUIRED",
                "Target changed after interruption; preserved files and backup",
                4,
                path=str(target),
                backup=str(old),
            )
            require(
                previous in (None, journal["old_signature"]),
                "RECOVERY_REQUIRED",
                "Backup changed after interruption",
                4,
                backup=str(old),
            )
            if previous is not None:
                remove_path(target)
                os.replace(old, target)
                sync_directory(target.parent)
            elif journal["old_signature"] is None:
                remove_path(target)
            else:
                require(
                    current == journal["old_signature"],
                    "RECOVERY_REQUIRED",
                    "Original target is missing; inspect backup manually",
                    4,
                    backup=str(old),
                )
            remove_path(stage)
        if journal["old_state"] is None:
            self.path.unlink(missing_ok=True)
            sync_directory(self.home)
        else:
            atomic_json(self.path, journal["old_state"])
        journal["phase"] = "rolled_back"
        atomic_json(journal_path, journal)
        self.state = journal["old_state"]
        for parent in journal["created_parents"]:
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
