"""TUI operation tests and an actual terminal session through a pseudo-TTY."""

from contextlib import redirect_stdout
from copy import deepcopy
import fcntl
from io import StringIO
import json
import os
from pathlib import Path
import pty
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest.mock import patch

from skills_admin import cli, library
from skills_admin.errors import Error
from skills_admin.storage import Store
from skills_admin.tui import Browser, clean, launch


class Screen:
    def __init__(self, keys, store=None):
        self.keys = iter(keys)
        self.store = store
        self.text = []

    def getmaxyx(self):
        return 28, 120

    def erase(self):
        pass

    def refresh(self):
        pass

    def keypad(self, enabled):
        pass

    def addnstr(self, row, column, text, limit, style):
        self.text.append(text[:limit])

    def get_wch(self):
        if self.store and self.store.home.exists():
            fd = os.open(self.store.home / "library.lock", os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        return next(self.keys)


class TUITest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.store = Store(self.base / "data")
        self.source = self.base / "code-review"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Review changes\n---\nRead the diff.\n"
        )
        self.target = self.base / "agent-skills"
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
            state = deepcopy(self.store.state)
            state["agents"] = {
                "test": library.agent_config(self.target, ".test/skills")
            }
            state["settings"]["onboarding_complete"] = True
            self.store.commit(state)
            library.install(self.store, str(self.source))
        self.browser = Browser(self.store)
        self.browser.refresh()

    def test_preview_and_filter_input(self):
        screen = Screen(["\n", "q", "q"], self.store)
        self.browser.run(screen)
        self.assertIn("Read the diff.", screen.text)
        query = self.browser.prompt(
            Screen(["a", "b", "\x7f", "\x15", "ż", "\n"]), "Filter"
        )
        self.assertEqual(query, "ż")
        self.assertIsNone(self.browser.prompt(Screen(["\x1b"]), "Filter"))
        self.assertNotIn("\x1b", clean("\x1b[31munsafe"))

    def test_review_cancel_deploy_undeploy_and_backup(self):
        before = self.store.path.read_bytes()
        self.browser.handle(Screen(["n"], self.store), "d")
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse(self.target.exists())
        self.browser.handle(Screen(["y"], self.store), "d")
        self.assertTrue((self.target / "code-review/SKILL.md").exists())
        self.assertEqual(self.browser.current()["state"], "managed")
        with self.assertRaises(Error):
            self.browser.handle(Screen([], self.store), "D")
        self.browser.handle(Screen(["y", "\n"], self.store), "x")
        self.assertFalse((self.target / "code-review").exists())
        self.assertTrue(list((self.store.home / "backups").glob("*/original/SKILL.md")))

    def test_conflict_stays_protected(self):
        self.browser.handle(Screen(["y"], self.store), "d")
        import shutil

        target = self.target / "code-review"
        target.unlink()
        shutil.copytree(self.store.skills / "code-review", target)
        with self.store.locked():
            state = deepcopy(self.store.state)
            state["deployments"][0]["mode"] = "copy"
            self.store.commit(state)
        path = self.target / "code-review/manual.txt"
        path.write_text("keep")
        with self.assertRaises(Error) as context:
            self.browser.handle(Screen(["y"], self.store), "d")
        self.assertEqual(context.exception.code, "LOCAL_CHANGES")
        self.assertEqual(path.read_text(), "keep")

    def test_init_requires_review_without_creating_data_on_cancel(self):
        store = Store(self.base / "fresh")
        Browser(store).run(Screen(["\x1b"]))
        self.assertFalse(store.home.exists())
        with (
            patch("skills_admin.agents.Path.home", return_value=self.base),
            patch("skills_admin.agents.evidence", return_value=[]),
        ):
            Browser(store).run(Screen(["y", "n", "y", "y", "\n", "q"], store))
        self.assertTrue(store.path.exists())

    def test_headless_and_default_dispatch(self):
        for arguments in (["--json"], ["--json", "tui"], ["tui"]):
            output = StringIO()
            with (
                patch("sys.stdin.isatty", return_value=False),
                redirect_stdout(output),
                patch("sys.stderr", new=StringIO()),
            ):
                self.assertEqual(cli.main(arguments), 2)
            if "--json" in arguments:
                self.assertFalse(json.loads(output.getvalue())["ok"])
                self.assertNotIn("\x1b", output.getvalue())
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("skills_admin.tui.launch", return_value=0) as launch,
        ):
            self.assertEqual(cli.main(["--home", str(self.store.home)]), 0)
            launch.assert_called_once()

    def test_offline_and_project_scope(self):
        browser = Browser(self.store, offline=True)
        with self.assertRaises(Error) as context:
            browser.command(
                "skills", "install", "https://example.test/skills.git", "--dry-run"
            )
        self.assertEqual(context.exception.code, "OFFLINE")
        browser.refresh()
        project = self.base / "project"
        project.mkdir()
        with patch.object(browser, "prompt", return_value=str(project)):
            browser.handle(Screen([]), "p")
        browser.handle(Screen(["y"], self.store), "d")
        self.assertTrue((project / ".test/skills/code-review/SKILL.md").exists())
        browser.handle(Screen([]), "m")
        self.assertEqual(browser.mode, "symlink")

    def test_install_filter_update_and_remove(self):
        source = self.base / "second-skill"
        source.mkdir()
        (source / "SKILL.md").write_text(
            "---\nname: second-skill\ndescription: Second skill\n---\n"
        )
        with patch.object(self.browser, "prompt", return_value=str(source)):
            self.browser.handle(Screen(["y"], self.store), "i")
        with patch.object(self.browser, "prompt", return_value="SECOND"):
            self.browser.handle(Screen([]), "/")
        self.assertEqual([row["name"] for row in self.browser.rows], ["second-skill"])
        self.browser.handle(Screen(["\n"]), "c")
        (source / "new.txt").write_text("upstream")
        diff = Screen(["\n"])
        self.browser.handle(diff, "f")
        self.assertTrue(any("new.txt" in line for line in diff.text))
        self.browser.handle(Screen(["y", "\n"], self.store), "u")
        self.assertTrue((self.store.skills / "second-skill/new.txt").exists())
        self.browser.handle(Screen(["y", "\n"], self.store), "D")
        self.assertFalse((self.store.skills / "second-skill").exists())

    def test_interrupted_bootstrap_can_be_recovered_in_tui(self):
        store = Store(self.base / "interrupted")

        def interrupt(phase):
            if phase == "after_journal":
                raise KeyboardInterrupt

        with (
            self.assertRaises(KeyboardInterrupt),
            store.locked(bootstrap=True),
            patch("skills_admin.storage.checkpoint", side_effect=interrupt),
        ):
            library.initialize(store)
        browser = Browser(store)
        browser.run(Screen(["\n", "R", "y", "q"], store))
        self.assertEqual(store.pending(), [])
        self.assertFalse(store.path.exists())
        self.assertIn("Recovery complete", browser.notice)

    def test_small_terminal_cannot_confirm_changes(self):
        screen = Screen(["y", "n"])
        with patch.object(screen, "getmaxyx", return_value=(8, 60)):
            self.assertFalse(
                self.browser.modal(screen, "Plan", "Remove skill", confirm=True)
            )

    def test_interrupted_write_reports_recovery_after_restoring_terminal(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("skills_admin.tui.curses.wrapper", side_effect=KeyboardInterrupt),
            patch.object(self.store, "pending", return_value=[Path("journal.json")]),
        ):
            with self.assertRaises(Error) as context:
                launch(self.store)
        self.assertEqual(context.exception.code, "RECOVERY_REQUIRED")

    def test_agent_discovery_can_be_reviewed_and_cancelled(self):
        with (
            patch("skills_admin.agents.Path.home", return_value=self.base),
            patch(
                "skills_admin.library.evidence",
                side_effect=lambda name: [{"kind": "configuration", "path": "test"}]
                if name in ("antigravity", "opencode")
                else [],
            ),
        ):
            self.browser.handle(Screen(["n"], self.store), "A")
            self.assertEqual(self.browser.agents, ["test"])
            self.browser.handle(Screen(["y"], self.store), "A")
        self.assertEqual(self.browser.agents, ["antigravity", "opencode", "test"])
        self.assertFalse((self.base / ".gemini/config/skills").exists())

    def test_actual_terminal_preview_and_deploy(self):
        master, slave = pty.openpty()
        original_modes = termios.tcgetattr(slave)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 120, 0, 0))
        process = subprocess.Popen(
            [sys.executable, "-m", "skills_admin", "--home", str(self.store.home)],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env={**os.environ, "TERM": "xterm-256color"},
            start_new_session=True,
        )
        os.close(slave)

        def wait_for(text):
            buffer = b""
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        buffer += os.read(master, 65536)
                    except OSError:
                        break
                    if text.encode() in buffer:
                        return
                if process.poll() is not None:
                    break
            self.fail(f"Missing terminal text {text!r}: {buffer!r}")

        try:
            wait_for("SKILLS ADMIN")
            os.write(master, b"\n")
            wait_for("Read the diff.")
            os.write(master, b"q")
            wait_for("SKILLS ADMIN")
            os.write(master, b"d")
            wait_for("Review changes")
            os.write(master, b"y")
            wait_for("Changes applied.")
            os.write(master, b"q")
            deadline = time.monotonic() + 5
            while process.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        os.read(master, 65536)
                    except OSError:
                        break
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(termios.tcgetattr(master), original_modes)
            self.assertTrue((self.target / "code-review/SKILL.md").exists())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            os.close(master)


if __name__ == "__main__":
    unittest.main()
