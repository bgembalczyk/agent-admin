"""First-run choices, deduplication, live links and recovery of adoption batches."""

from copy import deepcopy
import os
from pathlib import Path
import fcntl
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest.mock import patch

from skills_admin import agents, deployments, library, onboarding
from skills_admin.errors import Error
from skills_admin.storage import Store, atomic_json
from skills_admin.tui import Browser
from skills_admin.validation import signature
from test_tui import Screen


class OnboardingTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.enterContext(
            patch("skills_admin.agents.Path.home", return_value=self.base)
        )
        self.enterContext(patch("skills_admin.agents.evidence", return_value=[]))
        self.store = Store(self.base / "central")
        self.configs = {
            name: agents.agent_config(self.base / name / "skills", f".{name}/skills")
            for name in ("alpha", "beta")
        }

    def skill(self, agent, name="code-review", body="Read the diff.\n"):
        path = Path(self.configs[agent]["global_path"]) / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Review changes\n---\n{body}"
        )
        return path

    def scan(self, configs=None):
        rows = onboarding.inventory(
            self.store, configs or self.configs, self.store.state
        )
        return {row["id"]: row for row in rows}

    def adopt(
        self, reviewed, selected=None, configs=None, auto_add=False, dry_run=False
    ):
        with self.store.locked(bootstrap=True):
            return onboarding.apply(
                self.store,
                configs or self.configs,
                auto_add,
                list(reviewed) if selected is None else selected,
                reviewed,
                dry_run,
            )

    def test_initialization_requires_explicit_agents(self):
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
        self.assertEqual(self.store.state["agents"], {})
        self.assertFalse(self.store.state["settings"]["auto_add_agents"])
        self.assertFalse(self.store.state["settings"]["onboarding_complete"])

    def test_duplicates_are_detected_and_selected_copies_are_stored_once(self):
        first, second = self.skill("alpha"), self.skill("beta")
        reviewed = self.scan()
        self.assertEqual([item["duplicates"] for item in reviewed.values()], [2, 2])
        result = self.adopt(reviewed)
        self.assertEqual(len(result["backups"]), 2)
        self.assertTrue(first.is_symlink())
        self.assertTrue(second.is_symlink())
        self.assertEqual(len(list(self.store.skills.iterdir())), 1)
        self.assertEqual(first.resolve(), second.resolve())
        (self.store.skills / "code-review/shared.txt").write_text("one source")
        self.assertEqual((first / "shared.txt").read_text(), "one source")
        self.assertEqual((second / "shared.txt").read_text(), "one source")
        self.assertEqual(
            self.store.state["skills"]["code-review"]["source"]["kind"], "managed"
        )
        with self.store.locked(), self.assertRaises(Error) as context:
            library.upstream(self.store, "update", "code-review")
        self.assertEqual(context.exception.code, "NO_UPSTREAM")

    def test_unselected_skills_remain_untouched(self):
        first, second = self.skill("alpha"), self.skill("beta")
        before = signature(second)
        reviewed = self.scan()
        self.adopt(reviewed, selected=[str(first)])
        self.assertTrue(first.is_symlink())
        self.assertFalse(second.is_symlink())
        self.assertEqual(signature(second), before)

    def test_different_versions_require_an_explicit_choice(self):
        first = self.skill("alpha")
        second = self.skill("beta", body="Different content.\n")
        reviewed = self.scan()
        self.assertTrue(all(item["conflict"] for item in reviewed.values()))
        with self.assertRaises(Error) as context:
            self.adopt(reviewed)
        self.assertEqual(context.exception.code, "NAME_CONFLICT")
        self.assertFalse(first.is_symlink())
        self.assertFalse(second.is_symlink())
        self.assertFalse(self.store.path.exists())
        self.adopt(reviewed, selected=[str(first)])
        self.assertTrue(first.is_symlink())
        self.assertFalse(second.is_symlink())

    def test_conflicting_library_version_is_never_overwritten(self):
        first = self.skill("alpha")
        other = self.base / "import/code-review"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Central version\n---\n"
        )
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
            library.install(self.store, str(other))
        before = signature(self.store.skills / "code-review")
        reviewed = self.scan()
        self.assertTrue(reviewed[str(first)]["library_conflict"])
        with self.assertRaises(Error):
            self.adopt(reviewed)
        self.assertEqual(signature(self.store.skills / "code-review"), before)

    def test_review_is_revalidated_before_any_file_is_changed(self):
        first, second = self.skill("alpha"), self.skill("beta")
        reviewed = self.scan()
        (second / "late.txt").write_text("edit after review")
        with self.assertRaises(Error) as context:
            self.adopt(reviewed)
        self.assertEqual(context.exception.code, "LOCAL_CHANGES")
        self.assertFalse(first.is_symlink())
        self.assertFalse(second.is_symlink())
        self.assertFalse(self.store.path.exists())

    def test_existing_symlink_is_backed_up_without_changing_its_external_source(self):
        original = self.skill("alpha")
        external = self.base / "external-source"
        original.rename(external)
        original.symlink_to(external, target_is_directory=True)
        pointer = os.readlink(original)
        result = self.adopt(self.scan(), selected=[str(original)])
        self.assertEqual(original.resolve(), self.store.skills / "code-review")
        self.assertTrue(external.is_dir())
        self.assertEqual(os.readlink(result["backups"][0]), pointer)

    def test_existing_untracked_link_to_library_can_be_claimed_explicitly(self):
        source = self.skill("alpha")
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
            library.install(self.store, str(source))
        shutil.rmtree(source)
        source.symlink_to(self.store.skills / "code-review", target_is_directory=True)
        before = signature(self.store.skills / "code-review")
        self.adopt(self.scan(), selected=[str(source)])
        self.assertEqual(signature(self.store.skills / "code-review"), before)
        self.assertEqual(self.store.state["deployments"][0]["target"], str(source))

    def test_shared_roots_are_one_physical_choice(self):
        first = self.skill("alpha")
        root = Path(self.configs["alpha"]["global_path"])
        alias = self.base / "shared-root"
        alias.symlink_to(root, target_is_directory=True)
        self.configs["beta"] = agents.agent_config(alias)
        reviewed = self.scan()
        self.assertEqual(len(reviewed), 1)
        self.assertEqual(len(reviewed[str(first)]["owners"]), 2)
        self.adopt(reviewed)
        with self.store.locked():
            item = deployments.status(self.store, "beta", name="code-review")[0]
            self.assertEqual(item["state"], "shared")
            self.assertFalse(
                deployments.deploy(self.store, "deploy", "code-review", "beta")[
                    "changed"
                ]
            )

    def test_nested_and_legacy_locations_remain_manageable(self):
        configs = {"codex": agents.defaults()["codex"]}
        first = self.base / ".agents/skills/code-review"
        second = self.base / ".codex/skills/team/code-review"
        first.mkdir(parents=True)
        (first / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Review\n---\n"
        )
        shutil.copytree(first, second)
        reviewed = self.scan(configs)
        self.assertEqual(len(reviewed), 2)
        self.adopt(reviewed, configs=configs)
        with self.store.locked():
            rows = deployments.status(self.store, "codex", name="code-review")
            self.assertEqual([row["state"] for row in rows], ["managed", "managed"])
            deployments.deploy(self.store, "undeploy", "code-review", "codex", yes=True)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertTrue((self.store.skills / "code-review/SKILL.md").exists())

    def test_auto_add_is_opt_in_and_respects_explicit_exclusions(self):
        config = {"codex": agents.defaults()["codex"]}
        with patch(
            "skills_admin.agents.evidence",
            side_effect=lambda name: [{"path": "test"}]
            if name in ("codex", "claude-code")
            else [],
        ):
            self.adopt({}, configs=config, auto_add=True)
        self.assertEqual(
            self.store.state["settings"]["excluded_agents"], ["claude-code"]
        )
        with (
            patch("skills_admin.library.evidence", return_value=[{"path": "test"}]),
            self.store.locked(),
        ):
            library.auto_discover(self.store)
            self.assertIn("opencode", self.store.state["agents"])
            self.assertNotIn("claude-code", self.store.state["agents"])
            state = deepcopy(self.store.state)
            state["settings"]["auto_add_agents"] = False
            state["agents"].pop("cursor")
            self.store.commit(state)
            self.assertFalse(library.auto_discover(self.store)["changed"])
            self.assertNotIn("cursor", self.store.state["agents"])
        self.assertEqual(self.store.state["skills"], {})

    def test_wizard_cancellation_at_every_stage_preserves_everything(self):
        configs = {"codex": agents.defaults()["codex"]}
        self.configs = configs
        source = self.skill("codex")
        before = signature(source)
        sequences = [
            ["\x1b"],
            [" ", "y", "\x1b"],
            [" ", "y", "n", "\x1b"],
            [" ", "y", "n", " ", "y", "n"],
        ]
        with patch(
            "skills_admin.agents.evidence",
            side_effect=lambda name: [{"path": "test"}] if name == "codex" else [],
        ):
            for keys in sequences:
                with self.subTest(keys=keys):
                    self.assertFalse(Browser(self.store).setup(Screen(keys)))
                    self.assertFalse(self.store.home.exists())
                    self.assertEqual(signature(source), before)

    def test_wizard_applies_only_confirmed_choices(self):
        self.configs = {"codex": agents.defaults()["codex"]}
        source = self.skill("codex")
        with patch(
            "skills_admin.agents.evidence",
            side_effect=lambda name: [{"path": "test"}] if name == "codex" else [],
        ):
            self.assertTrue(
                Browser(self.store).setup(Screen([" ", "y", "n", " ", "y", "y", "\n"]))
            )
        self.assertEqual(list(self.store.state["agents"]), ["codex"])
        self.assertFalse(self.store.state["settings"]["auto_add_agents"])
        self.assertTrue(self.store.state["settings"]["onboarding_complete"])
        self.assertTrue(source.is_symlink())

    def test_batch_failure_rolls_back_all_prepared_files(self):
        first, second = self.skill("alpha"), self.skill("beta")
        reviewed = self.scan()
        real_link = Path.symlink_to
        calls = 0

        def fail_second(path, target, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise PermissionError("denied")
            return real_link(path, target, **kwargs)

        with (
            patch.object(Path, "symlink_to", new=fail_second),
            self.assertRaises(Error),
        ):
            self.adopt(reviewed)
        self.assertFalse(self.store.path.exists())
        self.assertFalse(first.is_symlink())
        self.assertFalse(second.is_symlink())
        self.assertFalse(self.store.skills.exists())
        self.assertEqual(self.store.pending(), [])

    def kill_during_batch(self, reviewed, phase, occurrence=1):
        pid = os.fork()
        if pid == 0:
            calls = 0

            def crash(current):
                nonlocal calls
                if current == phase:
                    calls += 1
                    if calls == occurrence:
                        os._exit(93)

            try:
                with patch("skills_admin.storage.checkpoint", side_effect=crash):
                    self.adopt(reviewed)
            except BaseException:
                os._exit(94)
            os._exit(95)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 93)

    def test_process_death_recovery_restores_entire_adoption_batch(self):
        first, second = self.skill("alpha"), self.skill("beta")
        for phase, occurrence in [
            ("after_prepare", 1),
            ("after_target", 1),
            ("after_target", 2),
            ("after_target", 3),
            ("after_state", 1),
        ]:
            with self.subTest(phase=phase, occurrence=occurrence):
                reviewed = self.scan()
                before = (signature(first), signature(second))
                self.kill_during_batch(reviewed, phase, occurrence)
                with self.store.locked(allow_missing=True):
                    self.store.recover()
                self.assertFalse(self.store.path.exists())
                self.assertEqual((signature(first), signature(second)), before)
                self.assertFalse(self.store.skills.exists())

    def test_recovery_preflights_every_target_before_restoring_any(self):
        first, second = self.skill("alpha"), self.skill("beta")
        self.kill_during_batch(self.scan(), "after_target", 3)
        second.unlink()
        second.mkdir()
        (second / "manual.txt").write_text("preserve")
        with self.store.locked(allow_missing=True), self.assertRaises(Error):
            self.store.recover()
        self.assertTrue(first.is_symlink())
        self.assertEqual((second / "manual.txt").read_text(), "preserve")
        self.assertTrue((self.store.skills / "code-review/SKILL.md").exists())

    def test_previous_release_single_target_journal_is_recoverable(self):
        first = self.skill("alpha")
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
            before = deepcopy(self.store.state)
            old = first.parent / "legacy-old"
            stage = first.parent / "legacy-stage"
            old_signature = signature(first)
            first.rename(old)
            first.symlink_to(old, target_is_directory=True)
            journal = self.store.home / "transactions/legacy/journal.json"
            atomic_json(
                journal,
                {
                    "phase": "pending",
                    "old_state": before,
                    "new_state": before,
                    "target": str(first),
                    "old": str(old),
                    "stage": str(stage),
                    "old_signature": old_signature,
                    "new_signature": signature(first),
                    "created_parents": [],
                },
            )
            self.store.recover()
        self.assertFalse(first.is_symlink())
        self.assertEqual(signature(first), old_signature)

    def test_full_first_run_in_a_real_terminal(self):
        self.configs = {"claude-code": agents.defaults()["claude-code"]}
        source = self.skill("claude-code")
        master, slave = pty.openpty()
        modes = termios.tcgetattr(slave)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 28, 120, 0, 0))
        script = "import sys; from skills_admin import agents,cli; original=agents.evidence; agents.evidence=lambda name: original(name) if name=='claude-code' else []; raise SystemExit(cli.main(sys.argv[1:]))"
        process = subprocess.Popen(
            [sys.executable, "-c", script, "--home", str(self.store.home), "setup"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env={**os.environ, "HOME": str(self.base), "TERM": "xterm-256color"},
            start_new_session=True,
        )
        os.close(slave)
        buffer = b""

        def wait_for(text):
            nonlocal buffer
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                position = buffer.find(text.encode())
                if position >= 0:
                    buffer = buffer[position + len(text.encode()) :]
                    return
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        buffer += os.read(master, 65536)
                    except OSError:
                        break
                if process.poll() is not None:
                    break
            self.fail(f"Missing wizard text {text!r}: {buffer!r}")

        try:
            wait_for("choose agents")
            os.write(master, b" y")
            wait_for("automatically add new agents?")
            os.write(master, b"n")
            wait_for("choose skills to centralize")
            os.write(master, b" y")
            wait_for("review and apply")
            os.write(master, b"y")
            wait_for("complete")
            os.write(master, b"\n")
            deadline = time.monotonic() + 5
            while process.poll() is None and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        os.read(master, 65536)
                    except OSError:
                        break
            self.assertEqual(process.wait(timeout=1), 0)
            self.assertEqual(termios.tcgetattr(master), modes)
            with self.store.locked():
                self.assertEqual(list(self.store.state["agents"]), ["claude-code"])
                self.assertFalse(self.store.state["settings"]["auto_add_agents"])
                self.assertTrue(self.store.state["settings"]["onboarding_complete"])
            self.assertTrue(source.is_symlink())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            os.close(master)


if __name__ == "__main__":
    unittest.main()
