"""Native skill directories and read-only discovery of supported agents."""

from pathlib import Path
import shutil

from .validation import relative_path


PROFILES = {
    "codex": {
        "global": ".agents/skills",
        "project": ".agents/skills",
        "commands": ("codex",),
        "markers": (".codex",),
        "apps": ("Codex.app",),
    },
    "claude-code": {
        "global": ".claude/skills",
        "project": ".claude/skills",
        "commands": ("claude",),
        "markers": (".claude",),
        "apps": ("Claude.app",),
    },
    "antigravity": {
        "global": ".gemini/config/skills",
        "project": ".agents/skills",
        "commands": ("agy", "antigravity"),
        "markers": (
            ".antigravity",
            ".gemini/antigravity",
            ".gemini/antigravity-cli",
            ".gemini/antigravity-ide",
        ),
        "apps": ("Antigravity.app",),
    },
    "opencode": {
        "global": ".config/opencode/skills",
        "project": ".opencode/skills",
        "commands": ("opencode",),
        "markers": (".config/opencode", ".opencode"),
        "apps": ("OpenCode.app", "opencode.app"),
    },
    "gemini-cli": {
        "global": ".gemini/skills",
        "project": ".gemini/skills",
        "commands": ("gemini",),
        "markers": (".gemini/settings.json", ".gemini/extensions"),
        "apps": (),
    },
    "cursor": {
        "global": ".cursor/skills",
        "project": ".cursor/skills",
        "commands": ("cursor", "cursor-agent"),
        "markers": (".cursor",),
        "apps": ("Cursor.app",),
    },
    "goose": {
        "global": ".config/goose/skills",
        "project": ".goose/skills",
        "commands": ("goose",),
        "markers": (".config/goose",),
        "apps": ("Goose.app", "goose.app"),
    },
    "github-copilot": {
        "global": ".copilot/skills",
        "project": ".github/skills",
        "commands": ("copilot",),
        "markers": (".copilot", ".config/github-copilot"),
        "apps": (),
    },
}


def agent_config(global_path, project_path=None):
    path = Path(global_path).expanduser().absolute()
    project = (
        relative_path(project_path).as_posix() if project_path is not None else None
    )
    return {
        "global_path": str(path),
        "global_resolved": str(path.resolve()),
        "project_path": project,
    }


def defaults():
    home = Path.home()
    return {
        name: agent_config(home / profile["global"], profile["project"])
        for name, profile in PROFILES.items()
    }


COMPATIBLE_ROOTS = {
    "codex": (".codex/skills",),
    "antigravity": (
        ".gemini/antigravity/skills",
        ".gemini/antigravity/global_skills",
        ".gemini/antigravity-cli/skills",
        ".gemini/skills",
    ),
    "opencode": (".claude/skills", ".agents/skills"),
    "gemini-cli": (".agents/skills",),
    "cursor": (".agents/skills", ".claude/skills", ".codex/skills"),
    "goose": (".agents/skills", ".claude/skills", ".config/agents/skills"),
    "github-copilot": (".claude/skills", ".agents/skills"),
}


def skill_roots(name, config):
    roots = [Path(config["global_path"])]
    profile = PROFILES.get(name)
    if profile and roots[0] == Path.home() / profile["global"]:
        roots.extend(Path.home() / path for path in COMPATIBLE_ROOTS.get(name, ()))
    return list(dict.fromkeys(path.resolve() for path in roots))


def evidence(name):
    """Presence is a detection hint, never proof of an agent version or activation."""
    profile = PROFILES.get(name)
    if profile is None:
        return []
    home = Path.home()
    found = []
    for command in profile["commands"]:
        executable = shutil.which(command)
        if executable:
            found.append({"kind": "executable", "path": executable})
    for marker in profile["markers"]:
        path = home / marker
        if path.exists():
            found.append({"kind": "configuration", "path": str(path)})
    for root in (Path("/Applications"), home / "Applications"):
        for app in profile["apps"]:
            path = root / app
            if path.is_dir():
                found.append({"kind": "application", "path": str(path)})
    if name == "github-copilot":
        root = home / ".vscode/extensions"
        if root.is_dir():
            for extension in sorted(root.glob("github.copilot-*")):
                if extension.is_dir():
                    found.append({"kind": "extension", "path": str(extension)})
    return found


def configured(agents):
    result = []
    for name, config in sorted(agents.items()):
        found = evidence(name)
        result.append(
            {
                "id": name,
                **config,
                "exists": Path(config["global_path"]).is_dir(),
                "builtin": name in PROFILES,
                "detected": bool(found) if name in PROFILES else None,
                "evidence": found,
            }
        )
    return result
