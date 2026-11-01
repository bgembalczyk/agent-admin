"""Command-line contract and presentation, independent of agent processes."""

import argparse
import errno
import json
import os
from pathlib import Path
import shutil
import sys

from . import __version__
from . import agents, deployments, library
from .errors import Error, require
from .storage import Store
from .validation import validate


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Error("INVALID_ARGUMENT", message)


def parser():
    root = Parser(
        prog="skills-admin", description="Manage AI agent skills on macOS and Linux."
    )
    root.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    root.add_argument("--home", help="Data directory (or SKILLS_ADMIN_HOME)")
    root.add_argument(
        "--json", action="store_true", help="Emit one JSON document, including errors"
    )
    root.add_argument(
        "--offline", action="store_true", help="Disallow remote source access"
    )
    groups = root.add_subparsers(dest="group")
    groups.add_parser("tui", help="Open the interactive terminal interface")
    groups.add_parser(
        "setup", help="Choose agents and existing skills for central management"
    )

    def mutation(p, yes=False):
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and show the plan without changing data",
        )
        if yes:
            p.add_argument(
                "--yes", action="store_true", help="Confirm the destructive operation"
            )

    def scope(p, required=True):
        p.add_argument("--agent", required=required, help="Agent ID")
        selection = p.add_mutually_exclusive_group(required=required)
        selection.add_argument(
            "--global",
            dest="global_scope",
            action="store_true",
            help="Use agent's global skills folder",
        )
        selection.add_argument(
            "--project", metavar="PATH", help="Use project-local skills folder"
        )

    p = groups.add_parser("init", help="Initialize an independent library")
    p.add_argument(
        "--agent",
        action="append",
        default=[],
        help="Register only this built-in agent (repeatable)",
    )
    p.add_argument(
        "--auto-add-agents",
        action="store_true",
        help="Opt in to automatic registration of newly detected agents",
    )
    mutation(p)
    p = groups.add_parser("doctor", help="Diagnose state and interrupted operations")
    p.add_argument(
        "--recover", action="store_true", help="Roll back interrupted operations"
    )
    mutation(p, yes=True)

    p = groups.add_parser("agents", help="Configure skill directory paths")
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List configured paths and their existence")
    p = commands.add_parser(
        "discover",
        help="Register detected built-in agents without changing existing paths",
    )
    mutation(p)
    for command in ("add", "set"):
        p = commands.add_parser(command, help=f"{command.capitalize()} agent paths")
        p.add_argument("name", metavar="ID")
        p.add_argument("--global-path", required=True)
        p.add_argument("--project-path")
        mutation(p)

    p = groups.add_parser("skills", help="Import, inspect and deploy skills")
    commands = p.add_subparsers(dest="command", required=True)
    p = commands.add_parser(
        "install", help="Import a local folder or Git skill into the library"
    )
    p.add_argument("source", metavar="SOURCE")
    p.add_argument(
        "--path", dest="subdir", help="Relative skill folder within Git repository"
    )
    p.add_argument("--ref", help="Git branch, tag or full commit SHA")
    mutation(p)
    p = commands.add_parser(
        "adopt", help="Copy one existing skill without taking over the original"
    )
    p.add_argument("source", metavar="PATH")
    mutation(p)
    p = commands.add_parser(
        "validate", help="Validate a local skill without initializing a library"
    )
    p.add_argument("path")
    p = commands.add_parser("list", help="List library skills")
    p.add_argument("--query", default="")
    p = commands.add_parser("show", help="Show metadata and optionally SKILL.md")
    p.add_argument("name")
    p.add_argument("--content", action="store_true")
    p = commands.add_parser(
        "remove", help="Remove a library skill that has no deployment records"
    )
    p.add_argument("name")
    mutation(p, yes=True)
    for command in ("deploy", "undeploy"):
        p = commands.add_parser(
            command, help=f"{command.capitalize()} one explicitly scoped skill"
        )
        p.add_argument("name")
        scope(p)
        if command == "deploy":
            p.add_argument("--mode", choices=("symlink",), default="symlink")
        p.add_argument(
            "--replace",
            action="store_true",
            help="Preserve a backup and replace local edits (requires --yes)",
        )
        mutation(p, yes=True)
    p = commands.add_parser(
        "status", help="Compare deployment records with actual files"
    )
    p.add_argument("name", nargs="?")
    scope(p)
    p = commands.add_parser("check", help="Check one source for content updates")
    p.add_argument("name")
    p = commands.add_parser(
        "update", help="Refresh the library; deployed copies are untouched"
    )
    p.add_argument("name")
    p.add_argument(
        "--discard-local",
        action="store_true",
        help="Preserve a backup and discard local library edits",
    )
    mutation(p, yes=True)
    p = commands.add_parser("diff", help="Compare library with a source or deployment")
    p.add_argument("name")
    p.add_argument("--upstream", action="store_true")
    scope(p, required=False)
    return root


def doctor(store, args):
    if args.recover:
        library.confirmation(args.yes, args.dry_run)
        actions = store.recover(args.dry_run)
        return library.result(actions, args.dry_run)
    require(
        not args.dry_run and not args.yes,
        "INVALID_ARGUMENT",
        "--dry-run and --yes require --recover",
    )
    issues = []
    pending = store.pending()
    if pending:
        issues.append(
            {"code": "RECOVERY_REQUIRED", "journals": [str(p) for p in pending]}
        )
    if store.state is None:
        issues.append({"code": "NOT_INITIALIZED"})
    else:
        for name in store.state["skills"]:
            try:
                library.skill_info(store, name)
            except (Error, OSError) as exc:
                issues.append({"skill": name, "message": str(exc)})
        for record in store.state["deployments"]:
            try:
                items = deployments.status(
                    store, record["agent"], record["project_root"], record["skill"]
                )
                issues.extend(
                    item for item in items if item["state"] in ("conflict", "missing")
                )
            except (Error, OSError) as exc:
                issues.append({"target": record["target"], "message": str(exc)})
        if any(
            s["source"]["kind"] == "git" for s in store.state["skills"].values()
        ) and not shutil.which("git"):
            issues.append({"code": "GIT_ERROR", "message": "Git is not installed"})
    require(
        not issues,
        "RECOVERY_REQUIRED",
        "Doctor found issues; no files were changed",
        4,
        issues=issues,
    )
    return {
        "healthy": True,
        "home": str(store.home),
        "git_available": bool(shutil.which("git")),
    }


def execute(store, args):
    dry_run = getattr(args, "dry_run", False)
    if args.group == "init":
        return library.initialize(store, dry_run, args.agent, args.auto_add_agents)
    if args.group == "doctor":
        return doctor(store, args)
    command = args.command
    if command in (
        "add",
        "set",
        "discover",
        "install",
        "adopt",
        "remove",
        "deploy",
        "undeploy",
        "update",
    ):
        store.ready()
    if args.group == "agents":
        if command == "list":
            return agents.configured(store.state["agents"])
        if command == "discover":
            return library.discover_agents(store, dry_run)
        return library.configure_agent(
            store, command, args.name, args.global_path, args.project_path, dry_run
        )
    if command in ("install", "adopt"):
        return library.install(
            store,
            args.source,
            getattr(args, "subdir", None),
            getattr(args, "ref", None),
            dry_run,
            args.offline,
        )
    if command == "list":
        items = [
            library.skill_info(store, name) for name in sorted(store.state["skills"])
        ]
        return [
            i
            for i in items
            if args.query.casefold() in (i["name"] + " " + i["description"]).casefold()
        ]
    if command == "show":
        return library.skill_info(store, args.name, args.content)
    if command == "remove":
        return library.remove(store, args.name, args.yes, dry_run)
    if command == "status":
        return deployments.status(store, args.agent, args.project, args.name)
    if command in ("deploy", "undeploy"):
        return deployments.deploy(
            store,
            command,
            args.name,
            args.agent,
            args.project,
            getattr(args, "mode", "symlink"),
            args.replace,
            args.yes,
            dry_run,
        )
    if command == "diff":
        if args.upstream:
            require(
                not args.agent and not args.project and not args.global_scope,
                "INVALID_ARGUMENT",
                "--upstream cannot be combined with deployment scope",
            )
        else:
            require(
                args.agent and (args.project or args.global_scope),
                "INVALID_ARGUMENT",
                "Choose --upstream or --agent with --global/--project",
            )
            library.skill_info(store, args.name)
            item = deployments.status(store, args.agent, args.project, args.name)[0]
            require(
                item["state"] not in ("conflict", "unmanaged"),
                "TARGET_CONFLICT",
                "Cannot compare an unmanaged or conflicting target",
                4,
                path=item["target"],
            )
            return {
                "skill": args.name,
                "files": library.compare_trees(
                    store.skills / args.name, Path(item["target"]).resolve()
                ),
            }
    return library.upstream(
        store,
        command,
        args.name,
        args.offline,
        dry_run,
        getattr(args, "discard_local", False),
        getattr(args, "yes", False),
    )


def render(data):
    if isinstance(data, list):
        if not data:
            print("No items.")
        for item in data:
            if "state" in item:
                print(
                    f"{item['name']}\t{item['state']}\t{item['mode'] or '-'}\t{item['target']}"
                )
            elif "id" in item:
                detection = (
                    "custom"
                    if not item["builtin"]
                    else "detected"
                    if item["detected"]
                    else "not detected"
                )
                print(
                    f"{item['id']}\t{item['global_path']}\t{'exists' if item['exists'] else 'not created'}\t{detection}"
                )
            else:
                print(f"{item['name']}\t{item['description']}")
    elif "files" in data:
        if not data["files"]:
            print("No differences.")
        for item in data["files"]:
            print(f"{item['change']}: {item['path']}")
            if item.get("patch"):
                print(item["patch"], end="" if item["patch"].endswith("\n") else "\n")
    else:
        for key, value in data.items():
            if key == "content":
                print(value, end="" if value.endswith("\n") else "\n")
            elif value is not None:
                text = (
                    json.dumps(value, ensure_ascii=False, default=str)
                    if isinstance(value, (list, dict))
                    else str(value)
                )
                print(f"{key}: {text}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    json_mode = "--json" in argv
    warnings = []
    try:
        args = parser().parse_args(argv)
        require(
            sys.platform == "darwin" or sys.platform.startswith("linux"),
            "INVALID_ARGUMENT",
            "Only macOS and Linux are supported",
        )
        store = Store(
            args.home or os.environ.get("SKILLS_ADMIN_HOME", "~/.skills-admin")
        )
        if args.group is None:
            require(
                not json_mode and sys.stdin.isatty() and sys.stdout.isatty(),
                "INVALID_ARGUMENT",
                "Choose a command; interactive mode requires a terminal. See --help.",
            )
            args.group = "tui"
        interactive_init = (
            args.group == "init"
            and not args.dry_run
            and not args.agent
            and not args.auto_add_agents
            and not json_mode
            and sys.stdin.isatty()
            and sys.stdout.isatty()
        )
        if args.group in ("tui", "setup") or interactive_init:
            require(
                not json_mode, "INVALID_ARGUMENT", "TUI cannot be combined with --json"
            )
            from .tui import launch

            return (
                launch(store, offline=args.offline, setup_only=True)
                if args.group == "setup" or interactive_init
                else launch(store, offline=args.offline)
            )
        if args.group == "skills" and args.command == "validate":
            data = validate(Path(args.path).expanduser().resolve())
            data.pop("content")
        elif args.group == "init" and args.dry_run and not store.path.exists():
            data = library.initialize(
                store, dry_run=True, selected=args.agent, auto_add=args.auto_add_agents
            )
        else:
            with store.locked(
                bootstrap=args.group == "init", allow_missing=args.group == "doctor"
            ):
                if (
                    not getattr(args, "dry_run", False)
                    and args.group
                    not in (
                        "init",
                        "doctor",
                    )
                    and not (args.group == "agents" and args.command != "list")
                ):
                    library.auto_discover(store)
                data = execute(store, args)
                if store.pending():
                    warnings.append(
                        "Interrupted operation detected; run doctor --recover --yes"
                    )
                if args.group == "doctor" and not shutil.which("git"):
                    warnings.append("Git is not installed; Git sources are unavailable")
        if json_mode:
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "ok": True,
                        "data": data,
                        "warnings": warnings,
                    },
                    ensure_ascii=False,
                    default=str,
                )
            )
        else:
            render(data)
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
        return 0
    except Error as exc:
        error = exc
    except OSError as exc:
        code = (
            "PERMISSION_DENIED"
            if exc.errno in (errno.EACCES, errno.EPERM)
            else "IO_ERROR"
        )
        error = Error(
            code,
            exc.strerror or "Filesystem operation failed",
            5,
            path=str(exc.filename) if exc.filename else None,
        )
    except KeyboardInterrupt:
        error = Error(
            "INTERRUPTED", "Interrupted; run doctor before retrying a write", 1
        )
    except Exception as exc:
        error = Error(
            "INTERNAL_ERROR",
            f"Unexpected {type(exc).__name__}; run doctor before retrying",
            1,
        )
    if json_mode:
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "ok": False,
                    "error": {
                        "code": error.code,
                        "message": str(error),
                        "details": error.details,
                    },
                    "warnings": warnings,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(f"{error.code}: {error}", file=sys.stderr)
        if error.details:
            print(json.dumps(error.details, ensure_ascii=False), file=sys.stderr)
    return error.exit_code
