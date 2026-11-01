"""End-to-end checks use temporary libraries, agents and local Git remotes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from skills_admin.validation import fingerprint


def snapshot(root):
    return {
        str(p.relative_to(root)): ("link", os.readlink(p))
        if p.is_symlink()
        else ("file", p.read_bytes(), p.stat().st_mode & 0o777)
        if p.is_file()
        else ("dir",)
        for p in root.rglob("*")
    }


class CLITest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.home = self.base / "library"
        self.source = self.base / "code-review"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Review changes\n---\nRead the diff.\n"
        )
        (self.source / "scripts").mkdir()
        (self.source / "scripts/check.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.source / "scripts/check.sh").chmod(0o755)
        (self.source / "empty").mkdir()
        self.agent = self.base / "agent"
        self.project = self.base / "project with spaces"
        self.project.mkdir()
        self.environment = os.environ.copy()
        self.cli("init")
        self.cli(
            "agents",
            "add",
            "test",
            "--global-path",
            str(self.agent),
            "--project-path",
            ".test/skills",
        )

    def cli(self, *arguments, code=0):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "skills_admin",
                "--json",
                "--home",
                str(self.home),
                *map(str, arguments),
            ],
            capture_output=True,
            text=True,
            env=self.environment,
        )
        self.assertEqual(
            result.returncode, code, (arguments, result.stdout, result.stderr)
        )
        payload = json.loads(result.stdout)
        self.assertEqual(payload["ok"], code == 0, payload)
        self.assertEqual(result.stderr, "")
        return payload["data"] if code == 0 else payload["error"]

    def install(self):
        return self.cli("skills", "install", self.source)

    def legacy_deploy(self):
        """Model an old installed copy; new deployments may only create links."""
        import shutil
        from skills_admin.storage import Store

        self.deploy()
        target = self.agent / "code-review"
        target.unlink()
        shutil.copytree(self.home / "skills/code-review", target)
        store = Store(self.home)
        with store.locked():
            state = json.loads(json.dumps(store.state))
            state["deployments"][0]["mode"] = "copy"
            store.commit(state)

    def deploy(self, *extra, code=0):
        return self.cli(
            "skills",
            "deploy",
            "code-review",
            "--agent",
            "test",
            "--global",
            *extra,
            code=code,
        )

    def test_init_and_import(self):
        before = snapshot(self.home)
        self.assertFalse(self.cli("init")["changed"])
        self.assertEqual(before, snapshot(self.home))
        self.assertFalse(self.agent.exists())
        self.assertEqual(self.home.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.home / "state.json").stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.install()["changed"])
        self.assertFalse(self.install()["changed"])
        self.assertEqual(
            fingerprint(self.source), fingerprint(self.home / "skills/code-review")
        )
        self.assertEqual(
            self.cli("skills", "list", "--query", "REVIEW")[0]["name"], "code-review"
        )
        self.assertEqual(self.cli("skills", "list", "--query", "missing"), [])
        self.assertIn(
            "Read the diff.",
            self.cli("skills", "show", "code-review", "--content")["content"],
        )
        self.assertEqual(
            self.cli("skills", "show", "absent", code=3)["code"], "NOT_FOUND"
        )
        (self.source / "new.txt").write_text("change")
        self.assertEqual(
            self.cli("skills", "install", self.source, code=4)["code"], "NAME_CONFLICT"
        )

    def test_only_explicit_agents_and_live_symlinks(self):
        self.install()
        self.deploy()
        self.assertTrue((self.agent / "code-review").is_symlink())
        self.deploy("--mode", "copy", code=2)
        self.home = self.base / "explicit-library"
        self.cli("init", "--agent", "codex", "--agent", "opencode")
        state = json.loads((self.home / "state.json").read_text())
        self.assertEqual(set(state["agents"]), {"codex", "opencode"})
        self.assertFalse(state["settings"]["auto_add_agents"])

    def test_validation_and_unsafe_sources(self):
        good = (self.source / "SKILL.md").read_text()
        for content in (
            "no frontmatter",
            "---\nname: code-review\ndescription: ''\n---",
            good.replace("code-review", "Code-Review"),
            good.replace("description:", "name: duplicate\ndescription:"),
            "---\nname: code-review\ndescription: &a value\nextra: *a\n---",
            "---\nname: code-review\ndescription: !!python/object:os.system {}\n---",
        ):
            with self.subTest(content=content):
                (self.source / "SKILL.md").write_text(content)
                self.assertEqual(
                    self.cli("skills", "validate", self.source, code=2)["code"],
                    "INVALID_SKILL",
                )
        (self.source / "SKILL.md").write_text(good)
        (self.source / "escape").symlink_to(self.base)
        self.cli("skills", "install", self.source, code=2)
        (self.source / "escape").unlink()
        os.mkfifo(self.source / "pipe")
        self.cli("skills", "install", self.source, code=2)
        (self.source / "pipe").unlink()
        self.assertFalse((self.home / "skills/code-review").exists())
        self.cli("skills", "validate", self.source)

    def test_deploy_global_project_and_remove(self):
        self.install()
        self.assertTrue(self.deploy()["changed"])
        self.assertFalse(self.deploy()["changed"])
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "managed",
        )
        self.cli(
            "skills",
            "deploy",
            "code-review",
            "--agent",
            "test",
            "--project",
            self.project,
        )
        self.assertTrue((self.project / ".test/skills/code-review/SKILL.md").exists())
        self.cli("skills", "remove", "code-review", "--yes", code=4)
        self.cli("agents", "set", "test", "--global-path", self.base / "other", code=4)
        self.cli(
            "skills", "undeploy", "code-review", "--agent", "test", "--global", code=2
        )
        self.cli(
            "skills", "undeploy", "code-review", "--agent", "test", "--global", "--yes"
        )
        self.cli(
            "skills",
            "undeploy",
            "code-review",
            "--agent",
            "test",
            "--project",
            self.project,
            "--yes",
        )
        self.cli("skills", "remove", "code-review", code=2)
        self.assertTrue(self.cli("skills", "remove", "code-review", "--yes")["changed"])
        self.assertEqual(self.cli("skills", "list"), [])

    def test_local_changes_backup_and_update(self):
        self.install()
        self.legacy_deploy()
        target = self.agent / "code-review"
        (target / "manual.txt").write_text("keep me")
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "modified",
        )
        self.assertEqual(self.deploy(code=4)["code"], "LOCAL_CHANGES")
        self.deploy("--replace", code=2)
        data = self.deploy("--replace", "--yes")
        self.assertEqual((Path(data["backup"]) / "manual.txt").read_text(), "keep me")
        self.legacy_deploy()
        (self.source / "new.txt").write_text("upstream")
        self.assertTrue(self.cli("skills", "check", "code-review")["update_available"])
        self.assertEqual(
            self.cli("skills", "diff", "code-review", "--upstream")["files"][0][
                "change"
            ],
            "added",
        )
        self.cli("skills", "update", "code-review")
        self.assertFalse((target / "new.txt").exists())
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "outdated",
        )
        self.deploy()
        (self.home / "skills/code-review/local.txt").write_text("local edit")
        self.cli("skills", "update", "code-review", code=4)
        data = self.cli("skills", "update", "code-review", "--discard-local", "--yes")
        self.assertEqual((Path(data["backup"]) / "local.txt").read_text(), "local edit")

    def test_foreign_adopt_missing_and_symlink_conflict(self):
        self.install()
        self.agent.mkdir()
        target = self.agent / "code-review"
        import shutil

        shutil.copytree(self.source, target)
        before = snapshot(target)
        self.assertEqual(
            self.deploy("--replace", "--yes", code=4)["code"], "TARGET_CONFLICT"
        )
        self.cli(
            "skills",
            "undeploy",
            "code-review",
            "--agent",
            "test",
            "--global",
            "--yes",
            code=4,
        )
        self.assertEqual(before, snapshot(target))
        shutil.rmtree(target)
        self.deploy("--mode", "symlink")
        self.assertTrue(target.is_symlink())
        (self.home / "skills/code-review/live.txt").write_text("live")
        self.assertEqual((target / "live.txt").read_text(), "live")
        target.unlink()
        target.symlink_to(self.source)
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "conflict",
        )
        self.cli(
            "skills",
            "undeploy",
            "code-review",
            "--agent",
            "test",
            "--global",
            "--yes",
            code=4,
        )
        target.unlink()
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "missing",
        )
        self.cli(
            "skills", "undeploy", "code-review", "--agent", "test", "--global", "--yes"
        )
        self.assertFalse(
            self.cli(
                "skills",
                "undeploy",
                "code-review",
                "--agent",
                "test",
                "--global",
                "--yes",
            )["changed"]
        )

    def test_adopt_does_not_claim_target(self):
        self.agent.mkdir()
        import shutil

        shutil.copytree(self.source, self.agent / "code-review")
        self.cli("skills", "adopt", self.agent / "code-review")
        self.assertEqual(
            self.cli("skills", "status", "--agent", "test", "--global")[0]["state"],
            "unmanaged",
        )
        self.deploy(code=4)

    def test_dry_run_all_mutations(self):
        before = snapshot(self.base)
        self.cli(
            "agents", "add", "other", "--global-path", self.base / "other", "--dry-run"
        )
        self.cli(
            "agents", "set", "test", "--global-path", self.base / "other", "--dry-run"
        )
        self.cli("skills", "install", self.source, "--dry-run")
        self.cli("skills", "adopt", self.source, "--dry-run")
        self.assertEqual(before, snapshot(self.base))
        self.install()
        for args in (
            ("skills", "remove", "code-review", "--dry-run"),
            ("skills", "update", "code-review", "--dry-run"),
            (
                "skills",
                "deploy",
                "code-review",
                "--agent",
                "test",
                "--global",
                "--dry-run",
            ),
            ("doctor", "--recover", "--dry-run"),
        ):
            before = snapshot(self.base)
            self.assertFalse(self.cli(*args)["changed"])
            self.assertEqual(before, snapshot(self.base))
        self.deploy()
        before = snapshot(self.base)
        self.cli(
            "skills",
            "undeploy",
            "code-review",
            "--agent",
            "test",
            "--global",
            "--dry-run",
        )
        self.assertEqual(before, snapshot(self.base))
        empty = self.base / "fresh"
        output = subprocess.run(
            [
                sys.executable,
                "-m",
                "skills_admin",
                "--home",
                str(empty),
                "init",
                "--dry-run",
            ],
            capture_output=True,
        )
        self.assertEqual(output.returncode, 0)
        self.assertFalse(empty.exists())

    def test_argument_errors_and_offline(self):
        for args in (
            ("skills", "deploy", "code-review", "--global"),
            ("skills", "deploy", "code-review", "--agent", "test"),
            (
                "skills",
                "deploy",
                "code-review",
                "--agent",
                "test",
                "--global",
                "--project",
                str(self.project),
            ),
            ("unknown",),
        ):
            self.assertEqual(self.cli(*args, code=2)["code"], "INVALID_ARGUMENT")
        self.cli("skills", "install", self.source, "--ref", "main", code=2)
        self.cli("skills", "install", "https://token@example.test/x.git", code=2)
        self.cli(
            "skills",
            "install",
            "https://example.test/x.git",
            "--path",
            "../outside",
            code=2,
        )
        self.assertEqual(
            self.cli(
                "--offline", "skills", "install", "https://example.test/x.git", code=6
            )["code"],
            "OFFLINE",
        )
        state_path = self.home / "state.json"
        state = json.loads(state_path.read_text())
        state["schema_version"] = 99
        state_path.write_text(json.dumps(state))
        before = state_path.read_bytes()
        self.cli("skills", "list", code=4)
        self.assertEqual(state_path.read_bytes(), before)

    def test_agent_alias_conflict(self):
        self.install()
        self.deploy()
        self.cli("agents", "add", "alias", "--global-path", self.agent)
        self.assertFalse(
            self.cli("skills", "deploy", "code-review", "--agent", "alias", "--global")[
                "changed"
            ]
        )
        self.assertEqual(
            self.cli("skills", "status", "code-review", "--agent", "alias", "--global")[
                0
            ]["state"],
            "shared",
        )

    def test_limits_and_symlink_permission_failure(self):
        from unittest.mock import patch
        from skills_admin import deployments
        from skills_admin.errors import Error
        from skills_admin.storage import Store
        from skills_admin.validation import validate

        for limit in ({"MAX_BYTES": 10}, {"MAX_FILES": 1}, {"MAX_MARKDOWN": 10}):
            with (
                self.subTest(limit=limit),
                patch.multiple("skills_admin.validation", **limit),
            ):
                with self.assertRaises(Error):
                    validate(self.source)
        self.install()
        store = Store(self.home)
        with (
            store.locked(),
            patch.object(Path, "symlink_to", side_effect=PermissionError("denied")),
        ):
            with self.assertRaises(Error) as error:
                deployments.deploy(
                    store, "deploy", "code-review", "test", mode="symlink"
                )
            self.assertEqual(error.exception.code, "SYMLINK_UNAVAILABLE")
            self.assertEqual(store.state["deployments"], [])
            self.assertEqual(store.pending(), [])
        self.assertFalse(self.agent.exists())

    @unittest.skipIf(os.geteuid() == 0, "root bypasses directory permissions")
    def test_permission_denied_leaves_no_partial_deployment(self):
        self.install()
        self.agent.mkdir(mode=0o500)
        try:
            self.assertEqual(self.deploy(code=5)["code"], "SYMLINK_UNAVAILABLE")
            self.assertEqual(list(self.agent.iterdir()), [])
        finally:
            self.agent.chmod(0o700)
        self.cli("doctor")

    def test_binary_and_text_diffs(self):
        self.install()
        self.legacy_deploy()
        (self.agent / "code-review/SKILL.md").write_text(
            (self.source / "SKILL.md").read_text() + "Edited.\n"
        )
        (self.agent / "code-review/binary.dat").write_bytes(b"\0\xff")
        files = self.cli(
            "skills", "diff", "code-review", "--agent", "test", "--global"
        )["files"]
        self.assertIn("+Edited.", files[0]["patch"])
        self.assertTrue(files[1]["binary"])

    def crash(self, phase, arguments=None):
        script = "import os,sys; from skills_admin import cli,storage; storage.checkpoint=lambda p: os._exit(91) if p==sys.argv[1] else None; raise SystemExit(cli.main(sys.argv[2:]))"
        output = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                phase,
                "--home",
                str(self.home),
                "--json",
                *(
                    arguments
                    or [
                        "skills",
                        "deploy",
                        "code-review",
                        "--agent",
                        "test",
                        "--global",
                    ]
                ),
            ],
            capture_output=True,
        )
        self.assertEqual(output.returncode, 91, output.stdout + output.stderr)

    def test_recovery_of_library_update_remove_and_initialization(self):
        self.install()
        before = snapshot(self.home / "skills/code-review")
        baseline = (self.home / "state.json").read_bytes()
        (self.source / "new.txt").write_text("new")
        for arguments in (
            ["skills", "update", "code-review"],
            ["skills", "remove", "code-review", "--yes"],
        ):
            with self.subTest(arguments=arguments):
                self.crash("after_state", arguments)
                self.cli("doctor", "--recover", "--yes")
                self.assertEqual(snapshot(self.home / "skills/code-review"), before)
                self.assertEqual((self.home / "state.json").read_bytes(), baseline)
        self.home = self.base / "fresh-library"
        self.crash("after_state", ["init"])
        self.cli("doctor", "--recover", "--yes")
        self.assertFalse((self.home / "state.json").exists())
        self.cli("init")
        self.cli("doctor")

    def test_renamed_upstream_is_a_conflict(self):
        self.install()
        (self.source / "SKILL.md").write_text(
            "---\nname: renamed\ndescription: New name\n---\n"
        )
        self.assertEqual(
            self.cli("skills", "update", "code-review", code=4)["code"], "NAME_CONFLICT"
        )

    def test_dry_run_init_detects_interrupted_bootstrap(self):
        self.home = self.base / "interrupted-init"
        self.crash("after_journal", ["init"])
        self.assertFalse((self.home / "state.json").exists())
        before = snapshot(self.home)
        self.assertEqual(
            self.cli("init", "--dry-run", code=4)["code"], "RECOVERY_REQUIRED"
        )
        self.assertEqual(before, snapshot(self.home))
        self.cli("doctor", "--recover", "--yes")
        self.cli("init")
        self.cli("doctor")

    def test_recovery_after_process_death(self):
        self.install()
        self.legacy_deploy()
        (self.source / "new.txt").write_text("new")
        self.cli("skills", "update", "code-review")
        baseline = (self.home / "state.json").read_bytes()
        target_before = snapshot(self.agent / "code-review")
        for phase in ("after_backup", "after_target", "after_state"):
            with self.subTest(phase=phase):
                self.crash(phase)
                self.cli("doctor", code=4)
                self.deploy(code=4)
                self.assertTrue(self.cli("doctor", "--recover", "--yes")["changed"])
                self.assertEqual((self.home / "state.json").read_bytes(), baseline)
                self.assertEqual(snapshot(self.agent / "code-review"), target_before)
                self.assertFalse(self.cli("doctor", "--recover", "--yes")["changed"])
                self.cli("doctor")

    def test_recovery_refuses_edits_after_crash(self):
        self.install()
        self.crash("after_target")
        target = self.agent / "code-review"
        target.unlink()
        target.mkdir()
        (target / "after-crash.txt").write_text("preserve")
        self.cli("doctor", "--recover", "--yes", code=4)
        self.assertEqual((target / "after-crash.txt").read_text(), "preserve")
        self.assertTrue(list((self.home / "transactions").glob("*/journal.json")))

    def test_process_lock(self):
        script = "import sys,time; from skills_admin.storage import Store; store=Store(sys.argv[1]); lock=store.locked(); lock.__enter__(); print('locked',flush=True); time.sleep(30)"
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(self.home)],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(process.stdout.readline().strip(), "locked")
            self.assertEqual(self.cli("skills", "list", code=7)["code"], "LOCKED")
        finally:
            process.terminate()
            process.wait(timeout=5)
            process.stdout.close()
        self.cli("skills", "list")

    def git(self, *arguments, cwd=None):
        result = subprocess.run(
            ["git", *map(str, arguments)],
            cwd=cwd,
            capture_output=True,
            env=self.environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode().strip()

    def make_remote(self):
        repo = self.base / "remote.git"
        repo.mkdir()
        self.git("init", "--initial-branch=main", repo)
        self.git("config", "user.name", "Test", cwd=repo)
        self.git("config", "user.email", "test@example.test", cwd=repo)
        import shutil

        shutil.copytree(self.source, repo / "skills/code-review")
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "initial", cwd=repo)
        self.environment.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.file://{self.base}/.insteadOf",
            GIT_CONFIG_VALUE_0="https://example.test/",
        )
        return repo

    def test_git_import_update_refs_and_unrelated_commit(self):
        repo = self.make_remote()
        data = self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--path",
            "skills/code-review",
        )
        self.assertEqual(data["source"]["ref"], "refs/heads/main")
        first = data["source"]["resolved_commit"]
        (repo / "unrelated.txt").write_text("unrelated")
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "unrelated", cwd=repo)
        self.assertFalse(self.cli("skills", "check", "code-review")["update_available"])
        (repo / "skills/code-review/new.txt").write_text("upstream")
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "update", cwd=repo)
        self.assertTrue(self.cli("skills", "check", "code-review")["update_available"])
        self.cli("skills", "update", "code-review")
        self.assertTrue((self.home / "skills/code-review/new.txt").exists())
        self.assertNotEqual(
            self.cli("skills", "show", "code-review")["source"]["resolved_commit"],
            first,
        )
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--path",
            "skills/code-review",
            "--ref",
            "nonexistent",
            code=6,
        )
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--ref",
            "main",
            code=2,
        )

    def test_pinned_commit_and_moving_tag(self):
        repo = self.make_remote()
        first = self.git("rev-parse", "HEAD", cwd=repo)
        self.git("tag", "stable", cwd=repo)
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--path",
            "skills/code-review",
            "--ref",
            first,
        )
        (repo / "skills/code-review/new.txt").write_text("new version")
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "new version", cwd=repo)
        self.assertFalse(self.cli("skills", "check", "code-review")["update_available"])
        self.assertFalse(self.cli("skills", "update", "code-review")["changed"])
        self.cli("skills", "remove", "code-review", "--yes")
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--path",
            "skills/code-review",
            "--ref",
            "stable",
        )
        self.git("tag", "-f", "stable", cwd=repo)
        self.assertTrue(self.cli("skills", "check", "code-review")["update_available"])
        data = self.cli("skills", "update", "code-review")
        self.assertEqual(data["previous_commit"], first)
        self.assertNotEqual(data["source"]["resolved_commit"], first)

    def test_git_collisions_rejected_before_writing(self):
        repo = self.make_remote()
        object_id = self.git("hash-object", "-w", self.source / "SKILL.md", cwd=repo)
        for name in ("File", "file"):
            self.git(
                "update-index",
                "--add",
                "--cacheinfo",
                f"100644,{object_id},skills/code-review/{name}",
                cwd=repo,
            )
        self.git("commit", "-m", "colliding paths", cwd=repo)
        error = self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--path",
            "skills/code-review",
            code=2,
        )
        self.assertEqual(error["code"], "INVALID_SKILL")

    def test_git_root_skill_ambiguous_ref_and_symlink(self):
        repo = self.make_remote()
        (repo / "SKILL.md").write_text(
            "---\nname: remote\ndescription: Root skill\n---\n"
        )
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "root skill", cwd=repo)
        self.git("tag", "main", cwd=repo)
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--ref",
            "main",
            code=6,
        )
        data = self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--ref",
            "refs/heads/main",
        )
        self.assertEqual(data["skill"], "remote")
        self.cli("skills", "remove", "remote", "--yes")
        (repo / "escape").symlink_to(self.source)
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", "symlink", cwd=repo)
        self.cli(
            "skills",
            "install",
            "https://example.test/remote.git",
            "--ref",
            "refs/heads/main",
            code=2,
        )


if __name__ == "__main__":
    unittest.main()
