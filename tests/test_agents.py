"""Native profiles, non-destructive discovery and common deployment behavior."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skills_admin import agents, cli, deployments, library
from skills_admin.errors import Error
from skills_admin.storage import Store


class AgentTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.enterContext(
            patch("skills_admin.agents.Path.home", return_value=self.base)
        )
        self.enterContext(patch("skills_admin.agents.shutil.which", return_value=None))
        self.store = Store(self.base / "library")
        with self.store.locked(bootstrap=True):
            library.initialize(self.store)
        self.source = self.base / "code-review"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Review changes\n---\nRead the diff.\n"
        )

    def test_default_paths(self):
        configs = agents.defaults()
        self.assertEqual(
            set(configs),
            {
                "codex",
                "claude-code",
                "antigravity",
                "opencode",
                "gemini-cli",
                "cursor",
                "goose",
                "github-copilot",
            },
        )
        for name, global_path, project_path in [
            ("antigravity", ".gemini/config/skills", ".agents/skills"),
            ("opencode", ".config/opencode/skills", ".opencode/skills"),
            ("gemini-cli", ".gemini/skills", ".gemini/skills"),
            ("cursor", ".cursor/skills", ".cursor/skills"),
            ("goose", ".config/goose/skills", ".goose/skills"),
            ("github-copilot", ".copilot/skills", ".github/skills"),
        ]:
            with self.subTest(agent=name):
                self.assertEqual(
                    configs[name]["global_path"], str(self.base / global_path)
                )
                self.assertEqual(configs[name]["project_path"], project_path)

    def test_detection_uses_commands_config_and_apps_without_executing(self):
        with (
            patch(
                "skills_admin.agents.shutil.which",
                side_effect=lambda command: "/bin/" + command
                if command in ("opencode", "agy")
                else None,
            ),
            patch(
                "subprocess.run",
                side_effect=AssertionError("Do not execute detected agents"),
            ),
        ):
            self.assertTrue(
                any(
                    item["kind"] == "executable" for item in agents.evidence("opencode")
                )
            )
            self.assertTrue(
                any(
                    item["path"] == "/bin/agy"
                    for item in agents.evidence("antigravity")
                )
            )
        (self.base / ".gemini/antigravity").mkdir(parents=True)
        self.assertTrue(agents.evidence("antigravity"))
        self.assertEqual(agents.evidence("gemini-cli"), [])
        (self.base / ".gemini/settings.json").touch()
        self.assertTrue(agents.evidence("gemini-cli"))
        (self.base / "Applications/OpenCode.app").mkdir(parents=True)
        self.assertTrue(
            any(item["kind"] == "application" for item in agents.evidence("opencode"))
        )
        self.assertEqual(agents.evidence("aider"), [])

    def test_list_separates_detection_from_skill_directory(self):
        (self.base / ".config/opencode").mkdir(parents=True)
        configs = agents.defaults()
        configs["custom"] = agents.agent_config(self.base / "custom")
        listed = {item["id"]: item for item in agents.configured(configs)}
        self.assertTrue(listed["opencode"]["detected"])
        self.assertFalse(listed["opencode"]["exists"])
        self.assertFalse(listed["custom"]["builtin"])
        self.assertIsNone(listed["custom"]["detected"])

    def test_discovery_preserves_existing_config_and_is_idempotent(self):
        with self.store.locked():
            state = deepcopy(self.store.state)
            custom = agents.agent_config(self.base / "custom-codex", ".custom/skills")
            state["agents"] = {"codex": custom}
            self.store.commit(state)
        detected = {"codex", "antigravity", "opencode", "goose"}
        with (
            patch(
                "skills_admin.library.evidence",
                side_effect=lambda name: [{"kind": "configuration", "path": "test"}]
                if name in detected
                else [],
            ),
            self.store.locked(),
        ):
            before = self.store.path.read_bytes()
            plan = library.discover_agents(self.store, dry_run=True)
            self.assertFalse(plan["changed"])
            self.assertEqual(plan["added"], ["antigravity", "goose", "opencode"])
            self.assertEqual(self.store.path.read_bytes(), before)
            applied = library.discover_agents(self.store)
            self.assertTrue(applied["changed"])
            self.assertEqual(self.store.state["agents"]["codex"], custom)
            self.assertFalse(library.discover_agents(self.store)["changed"])
        for name in ("antigravity", "opencode", "goose"):
            self.assertFalse(Path(agents.defaults()[name]["global_path"]).exists())

    def test_every_builtin_deploys_globally_and_in_projects(self):
        with self.store.locked():
            library.install(self.store, str(self.source))
            for name, config in agents.defaults().items():
                with self.subTest(agent=name):
                    project = self.base / "projects" / name
                    project.mkdir(parents=True)
                    for root in (None, str(project)):
                        deployments.deploy(
                            self.store, "deploy", "code-review", name, project=root
                        )
                        target = (
                            Path(config["global_path"])
                            if root is None
                            else project / config["project_path"]
                        )
                        self.assertTrue((target / "code-review/SKILL.md").exists())
                        self.assertEqual(
                            deployments.status(self.store, name, root, "code-review")[
                                0
                            ]["state"],
                            "managed",
                        )
                        deployments.deploy(
                            self.store,
                            "undeploy",
                            "code-review",
                            name,
                            project=root,
                            yes=True,
                        )

    def test_shared_project_directory_does_not_change_owner(self):
        project = self.base / "project"
        project.mkdir()
        with self.store.locked():
            library.install(self.store, str(self.source))
            deployments.deploy(
                self.store, "deploy", "code-review", "codex", project=str(project)
            )
            item = deployments.status(
                self.store, "antigravity", str(project), "code-review"
            )[0]
            self.assertEqual(item["managed_by"][0]["agent"], "codex")
            before = self.store.path.read_bytes()
            with self.assertRaises(Error) as context:
                deployments.deploy(
                    self.store,
                    "deploy",
                    "code-review",
                    "antigravity",
                    project=str(project),
                )
            self.assertEqual(context.exception.code, "TARGET_CONFLICT")
            self.assertEqual(
                context.exception.details["managed_by"][0]["agent"], "codex"
            )
            self.assertEqual(self.store.path.read_bytes(), before)

    def test_discover_cli_json_uses_mutation_contract(self):
        with self.store.locked():
            state = deepcopy(self.store.state)
            state["agents"] = {}
            self.store.commit(state)
        output = StringIO()
        with (
            patch(
                "skills_admin.library.evidence",
                side_effect=lambda name: [{"path": "test"}]
                if name == "opencode"
                else [],
            ),
            redirect_stdout(output),
        ):
            exit_code = cli.main(
                [
                    "--home",
                    str(self.store.home),
                    "--json",
                    "agents",
                    "discover",
                    "--dry-run",
                ]
            )
        self.assertEqual(exit_code, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(payload["data"]["added"], ["opencode"])
        self.assertFalse(payload["data"]["changed"])


if __name__ == "__main__":
    unittest.main()
