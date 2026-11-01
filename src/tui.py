"""Keyboard-driven terminal interface using the same operations as the CLI."""

import curses
from pathlib import Path
import sys
import textwrap

from .cli import execute, parser
from . import deployments, library, onboarding
from .errors import Error, require
from .validation import metadata


def clean(text):
    """Keep source content from injecting terminal control characters."""
    return "".join(char if char.isprintable() else " " for char in str(text))


def write(screen, row, column, text, style=0):
    height, width = screen.getmaxyx()
    if 0 <= row < height and 0 <= column < width - 1:
        try:
            screen.addnstr(row, column, clean(text), width - column - 1, style)
        except curses.error:
            pass  # A resize can invalidate coordinates between measuring and drawing.


def wrapped(text, width):
    return [
        part
        for line in str(text).splitlines()
        for part in (
            textwrap.wrap(clean(line), max(1, width), replace_whitespace=False) or [""]
        )
    ]


class Browser:
    def __init__(self, store, offline=False, setup_only=False):
        self.store = store
        self.offline = offline
        self.setup_only = setup_only
        self.agent = None
        self.agents = []
        self.project = None
        self.mode = "symlink"
        self.query = ""
        self.rows = []
        self.selected = 0
        self.notice = "Ready"

    def command(self, *arguments):
        options = ["--home", str(self.store.home)]
        if self.offline:
            options.append("--offline")
        args = parser().parse_args([*options, *arguments])
        if args.group == "init" and args.dry_run and not self.store.path.exists():
            return execute(self.store, args)
        # Release the lock before drawing a dialog or waiting for a key.
        with self.store.locked(
            bootstrap=args.group == "init", allow_missing=args.group == "doctor"
        ):
            return execute(self.store, args)

    def refresh(self):
        name = self.current().get("name")
        with self.store.locked():
            library.auto_discover(self.store)
            self.agents = sorted(self.store.state["agents"])
            if self.agent not in self.agents:
                self.agent = self.agents[0] if self.agents else None
            rows = (
                deployments.status(self.store, self.agent, self.project)
                if self.agent
                else [
                    {"name": name, "state": "library", "mode": None}
                    for name in sorted(self.store.state["skills"])
                ]
            )
            for row in rows:
                row["in_library"] = row["name"] in self.store.state["skills"]
                if row["in_library"]:
                    try:
                        row["description"] = metadata(
                            self.store.skills / row["name"], row["name"]
                        )["description"]
                    except (Error, OSError) as exc:
                        row["description"] = str(exc)
                else:
                    row["description"] = (
                        "Outside library; import with 'adopt' before managing."
                    )
            self.rows = [
                row
                for row in rows
                if self.query.casefold()
                in (row["name"] + " " + row["description"]).casefold()
            ]
        self.selected = next(
            (i for i, row in enumerate(self.rows) if row["name"] == name),
            min(self.selected, max(0, len(self.rows) - 1)),
        )

    def current(self):
        return self.rows[self.selected] if self.rows else {}

    def scope(self):
        require(
            self.agent,
            "INVALID_ARGUMENT",
            "Add an agent using 'skills-admin agents add' first",
        )
        return [
            "--agent",
            self.agent,
            *(["--project", self.project] if self.project else ["--global"]),
        ]

    def draw(self, screen):
        screen.erase()
        height, width = screen.getmaxyx()
        write(screen, 0, 1, "SKILLS ADMIN", curses.A_BOLD)
        write(
            screen,
            1,
            1,
            f"Agent: {self.agent or '-'} | Scope: {self.project or 'global'} | Deploy: {self.mode}"
            + (" | OFFLINE" if self.offline else ""),
        )
        write(
            screen,
            2,
            1,
            f"Library: {self.store.home} | Filter: {self.query or '(all)'}",
        )
        if height < 14 or width < 72:
            write(
                screen,
                4,
                1,
                "Resize terminal to at least 72 columns x 14 rows. q: quit",
            )
            screen.refresh()
            return
        split = width // 2 if width >= 110 else width
        write(
            screen,
            4,
            1,
            "SKILL                         STATE       MODE",
            curses.A_BOLD,
        )
        capacity = max(1, height - 9)
        start = max(0, self.selected - capacity + 1)
        if not self.rows:
            write(screen, 5, 1, "No skills. i: install | /: change filter")
        for offset, row in enumerate(self.rows[start : start + capacity]):
            label = (
                f"{row['name'][:28]:28}  {row['state']:10}  {row.get('mode') or '-'}"
            )
            write(
                screen,
                5 + offset,
                1,
                label[: split - 2],
                curses.A_REVERSE if start + offset == self.selected else 0,
            )
        if split < width and self.current():
            item = self.current()
            detail = f"{item['name']}\n\n{item['description']}\n\nTarget: {item.get('target', '-')}\n\nEnter: read SKILL.md"
            for i, line in enumerate(wrapped(detail, width - split - 3)[: height - 9]):
                write(screen, 4 + i, split + 1, line)
        write(screen, height - 4, 1, self.notice)
        write(
            screen,
            height - 3,
            1,
            "j/k:move Enter:preview /:filter a:agent p:project S:setup",
        )
        write(
            screen,
            height - 2,
            1,
            "i:install  d:deploy  x:undeploy  u:update  D:remove  ?:help  q:quit",
        )
        screen.refresh()

    def modal(self, screen, title, text, confirm=False):
        offset = 0
        while True:
            screen.erase()
            height, width = screen.getmaxyx()
            lines = wrapped(text, width - 4)
            capacity = max(1, height - 5)
            offset = min(offset, max(0, len(lines) - capacity))
            write(screen, 0, 1, title, curses.A_BOLD)
            for i, line in enumerate(lines[offset : offset + capacity]):
                write(screen, 2 + i, 1, line)
            write(
                screen,
                height - 2,
                1,
                (
                    "y: confirm  n/Esc: cancel  j/k: scroll"
                    if height >= 14 and width >= 72
                    else "Resize to 72x14 before confirming; Esc: cancel"
                )
                if confirm
                else "Enter/Esc: close  j/k: scroll",
            )
            screen.refresh()
            key = screen.get_wch()
            if confirm and key == "y" and height >= 14 and width >= 72:
                return True
            if key in ("\x1b", "q", "n") or (
                not confirm and key in ("\n", "\r", curses.KEY_ENTER)
            ):
                return False
            if key in (curses.KEY_DOWN, "j"):
                offset = min(offset + 1, max(0, len(lines) - capacity))
            elif key in (curses.KEY_UP, "k"):
                offset = max(0, offset - 1)
            elif key == curses.KEY_NPAGE:
                offset += capacity
            elif key == curses.KEY_PPAGE:
                offset = max(0, offset - capacity)

    def prompt(self, screen, title, initial=""):
        value = initial
        while True:
            screen.erase()
            height, width = screen.getmaxyx()
            write(screen, 0, 1, title, curses.A_BOLD)
            write(screen, 2, 1, "> " + value[-max(1, width - 5) :], curses.A_REVERSE)
            write(
                screen,
                height - 2,
                1,
                "Enter: accept  Esc: cancel  Backspace: delete  Ctrl-U: clear",
            )
            screen.refresh()
            key = screen.get_wch()
            if key == "\x1b":
                return None
            if key in ("\n", "\r", curses.KEY_ENTER):
                return value.strip()
            if key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                value = value[:-1]
            elif key == "\x15":
                value = ""
            elif isinstance(key, str) and key.isprintable():
                value += key

    def apply(self, screen, arguments):
        self.notice = "Preparing plan..."
        self.draw(screen)
        plan = self.command(*arguments, "--dry-run")
        if not plan["actions"]:
            self.notice = "No changes needed."
            return
        lines = [
            f"{item['type']}: {item['path']}\n{item['reason']}"
            for item in plan["actions"]
        ]
        for deployment in plan.get("deployments", []):
            lines.append(f"{deployment['effect']}: {deployment['target']}")
        if not self.modal(screen, "Review changes", "\n\n".join(lines), confirm=True):
            self.notice = "Cancelled."
            return
        self.notice = "Applying changes..."
        self.draw(screen)
        data = self.command(*arguments)
        if self.store.path.exists():
            self.refresh()
        else:
            self.rows = []
        self.notice = "Changes applied." if data["changed"] else "No changes needed."
        if not self.store.path.exists():
            self.notice = (
                "Recovery complete. Quit and reopen to initialize the library."
            )
        if data.get("backup"):
            self.modal(screen, "Changes applied", f"Backup saved to:\n{data['backup']}")

    def handle(self, screen, key):
        if key in (curses.KEY_DOWN, "j"):
            self.selected = min(self.selected + 1, max(0, len(self.rows) - 1))
        elif key in (curses.KEY_UP, "k"):
            self.selected = max(0, self.selected - 1)
        elif key == "r":
            self.refresh()
            self.notice = "Refreshed."
        elif key == "/":
            query = self.prompt(
                screen, "Filter skills by name or description", self.query
            )
            if query is not None:
                self.query = query
                self.refresh()
        elif key == "a" and self.agents:
            agent = self.agents[(self.agents.index(self.agent) + 1) % len(self.agents)]
            with self.store.locked():
                deployments.context(self.store, agent, self.project)
            self.agent = agent
            self.refresh()
        elif key == "A":
            self.apply(screen, ["agents", "discover"])
        elif key == "p":
            project = self.prompt(
                screen, "Project directory (empty = global)", self.project or ""
            )
            if project is not None:
                candidate = (
                    str(Path(project).expanduser().resolve()) if project else None
                )
                with self.store.locked():
                    deployments.context(self.store, self.agent, candidate)
                self.project = candidate
                self.refresh()
        elif key == "S":
            self.setup(screen)
        elif key in ("?", "h"):
            self.modal(
                screen,
                "Keyboard help",
                "j/k or arrows: select a skill\nEnter: preview SKILL.md\n/: filter; clear with Ctrl-U\na: next configured agent\nA: discover allowed new agents\nS: choose agents, auto-add policy and skills to centralize\np: project path; empty for global\ni: install local folder or Git URL\nb: import one local skill without taking over its folder\nd: deploy selected skill with a symlink\nx: undeploy selected skill\nu: update library from source\nc: check upstream updates\nf: diff library against upstream\nD: remove selected library skill\nr: refresh files and agent configuration\n!: diagnose library\nR: recover an interrupted operation\nq: quit\n\nChanges require review and y to confirm. Symlinks expose edits and updates immediately. Conflicts are never overwritten.",
            )
        elif key in ("i", "b"):
            source = self.prompt(
                screen,
                "Local skill directory or Git URL"
                if key == "i"
                else "Local skill directory to adopt",
            )
            if source:
                arguments = ["skills", "install" if key == "i" else "adopt", source]
                if key == "i" and "://" in source:
                    subdir = self.prompt(
                        screen, "Skill path in repository (empty = root)"
                    )
                    if subdir is None:
                        return
                    ref = self.prompt(
                        screen, "Git branch/tag/commit (empty = default branch)"
                    )
                    if ref is None:
                        return
                    if subdir:
                        arguments += ["--path", subdir]
                    if ref:
                        arguments += ["--ref", ref]
                self.apply(screen, arguments)
        elif key == "R":
            self.apply(screen, ["doctor", "--recover", "--yes"])
        elif key == "!":
            data = self.command("doctor")
            self.modal(
                screen,
                "Doctor",
                "Library is healthy." if data["healthy"] else str(data),
            )
        elif key in ("\n", "\r", curses.KEY_ENTER, "d", "x", "u", "D", "c", "f"):
            item = self.current()
            require(item, "NOT_FOUND", "Select a skill first", 3)
            name = item["name"]
            if key in ("\n", "\r", curses.KEY_ENTER):
                if item["in_library"]:
                    info = self.command("skills", "show", name, "--content")
                    source = info["source"]
                    self.modal(
                        screen,
                        name,
                        f"Source: {source.get('path', source.get('url'))}\n\n{info['content']}",
                    )
                else:
                    self.modal(
                        screen,
                        name,
                        f"Unmanaged skill\n{item['target']}\n\nUse b to import a copy into the library. This will not take ownership of the original directory.",
                    )
            elif key == "d":
                self.apply(
                    screen,
                    ["skills", "deploy", name, *self.scope(), "--mode", self.mode],
                )
            elif key == "x":
                self.apply(screen, ["skills", "undeploy", name, *self.scope(), "--yes"])
            elif key == "u":
                self.apply(screen, ["skills", "update", name])
            elif key == "D":
                self.apply(screen, ["skills", "remove", name, "--yes"])
            elif key == "c":
                self.notice = "Checking upstream..."
                self.draw(screen)
                data = self.command("skills", "check", name)
                self.notice = (
                    "Upstream update available."
                    if data["update_available"]
                    else "No upstream content changes."
                )
                self.modal(
                    screen,
                    name,
                    self.notice,
                )
            elif key == "f":
                self.notice = "Reading upstream..."
                self.draw(screen)
                data = self.command("skills", "diff", name, "--upstream")
                self.notice = f"Upstream differences: {len(data['files'])} entries."
                self.modal(
                    screen,
                    "Upstream diff",
                    "\n".join(
                        f"{item['change']}: {item['path']}\n{item.get('patch', '')}"
                        for item in data["files"]
                    )
                    or "No differences.",
                )

    def choose(self, screen, title, items, selected=()):
        selected, index = set(selected), 0
        while True:
            screen.erase()
            height, width = screen.getmaxyx()
            write(screen, 0, 1, title, curses.A_BOLD)
            capacity = max(1, height - 7)
            start = max(0, index - capacity + 1)
            for offset, item in enumerate(items[start : start + capacity]):
                marker = (
                    "-"
                    if item.get("disabled")
                    else "x"
                    if item["id"] in selected
                    else " "
                )
                write(
                    screen,
                    2 + offset,
                    1,
                    f"[{marker}] {item['label']}",
                    curses.A_REVERSE if start + offset == index else 0,
                )
            if not items:
                write(
                    screen, 2, 1, "Nothing found. Continue to keep an empty selection."
                )
            write(
                screen,
                height - 4,
                1,
                f"Selected: {len(selected)}. Nothing is changed until final confirmation.",
            )
            write(
                screen,
                height - 2,
                1,
                "Space:toggle j/k/PgUp/PgDn:move Enter:details y:next Esc:cancel",
            )
            screen.refresh()
            key = screen.get_wch()
            if key in ("\x1b", "q"):
                return None
            if height < 14 or width < 72:
                continue
            if key == "y":
                return selected
            if key in (curses.KEY_DOWN, "j"):
                index = min(index + 1, max(0, len(items) - 1))
            elif key in (curses.KEY_UP, "k"):
                index = max(0, index - 1)
            elif key == curses.KEY_NPAGE:
                index = min(index + capacity, max(0, len(items) - 1))
            elif key == curses.KEY_PPAGE:
                index = max(0, index - capacity)
            elif items and key in ("\n", "\r", curses.KEY_ENTER):
                self.modal(screen, items[index]["label"], items[index]["details"])
            elif items and key == " ":
                item = items[index]
                if item.get("disabled") or (
                    item.get("locked") and item["id"] in selected
                ):
                    self.modal(screen, "Cannot change selection", item["details"])
                elif item["id"] in selected:
                    selected.remove(item["id"])
                elif any(
                    other["id"] in selected
                    and other.get("name") == item.get("name")
                    and item.get("hash")
                    and other.get("hash") != item["hash"]
                    for other in items
                ):
                    self.modal(
                        screen,
                        "Different content versions",
                        "Choose only one version of this name. Other versions remain untouched.",
                    )
                else:
                    selected.add(item["id"])

    def setup(self, screen):
        previous = onboarding.current_state(self.store)
        found = onboarding.candidates(previous)
        items = [
            {
                "id": item["id"],
                "label": item["id"]
                + (" (has managed deployments)" if item["locked"] else ""),
                "locked": item["locked"],
                "details": item["config"]["global_path"]
                + "\n\nSpace selects this agent. Agents with managed deployments must be undeployed before exclusion.",
            }
            for item in found
        ]
        selected = self.choose(
            screen,
            "Setup 1/3: choose agents",
            items,
            (previous or {}).get("agents", {}),
        )
        if selected is None:
            return False
        configs = {
            item["id"]: item["config"] for item in found if item["id"] in selected
        }
        while True:
            screen.erase()
            write(screen, 0, 1, "Setup: automatically add new agents?", curses.A_BOLD)
            for i, line in enumerate(
                wrapped(
                    "y: automatically register newly detected agents on future runs.\nn: ask through setup; do not register automatically.\n\nAgents excluded above stay excluded. New agents' skills are never imported automatically.\n\nEsc: cancel setup without changes.",
                    screen.getmaxyx()[1] - 4,
                )
            ):
                write(screen, 2 + i, 1, line)
            screen.refresh()
            key = screen.get_wch()
            if key == "\x1b":
                return False
            if key in ("y", "n"):
                auto_add = key == "y"
                break
        self.notice = "Scanning selected agents and compatible skill directories..."
        self.draw(screen)
        rows = onboarding.inventory(self.store, configs, previous)
        skills = []
        for item in rows:
            flags = (
                [f"duplicates: {item['duplicates']}"] if item["duplicates"] > 1 else []
            )
            if item["conflict"]:
                flags.append(
                    "DIFFERENT VERSIONS " + (item["hash"][-8:] if item["hash"] else "")
                )
            if item["library_conflict"]:
                flags.append("LIBRARY CONFLICT")
            if item["managed"]:
                flags.append("already linked")
            if item["error"]:
                flags.append("cannot import")
            owners = ", ".join(owner["agent"] for owner in item["owners"])
            identical = "\n".join(
                other["target"]
                for other in rows
                if item["hash"]
                and other["name"] == item["name"]
                and other["hash"] == item["hash"]
            )
            skills.append(
                {
                    **item,
                    "label": f"{item['name']} ({owners})"
                    + (" [" + "; ".join(flags) + "]" if flags else ""),
                    "disabled": bool(
                        item["error"] or item["library_conflict"] or item["managed"]
                    ),
                    "details": f"{item['target']}\n\nAgents: {owners}\nIdentical instances: {item['duplicates']}\n{identical}\n\n{item.get('description', '')}\n{item['error'] or ''}\n\nSelected directories become symlinks to the central library. Identical selected skills are stored once. Different content versions cannot share one library name. Unselected directories remain untouched; shared locations may also be read by other agents.",
                }
            )
        adopted = self.choose(screen, "Setup 2/3: choose skills to centralize", skills)
        if adopted is None:
            return False
        reviewed = {item["id"]: item for item in rows}
        if self.store.path.exists():
            with self.store.locked():
                preview = onboarding.apply(
                    self.store, configs, auto_add, adopted, reviewed, dry_run=True
                )
        else:
            self.store.state = None
            preview = onboarding.apply(
                self.store, configs, auto_add, adopted, reviewed, dry_run=True
            )
        summary = "\n\n".join(
            f"{action['type']}: {action['path']}\n{action['reason']}"
            for action in preview["actions"]
        )
        if not self.modal(screen, "Setup 3/3: review and apply", summary, confirm=True):
            return False
        with self.store.locked(bootstrap=True):
            data = onboarding.apply(self.store, configs, auto_add, adopted, reviewed)
        self.refresh()
        self.notice = "Setup complete. Selected skills use live symlinks."
        self.modal(
            screen,
            "Setup complete",
            self.notice
            + (
                "\n\nBackups:\n" + "\n".join(data["backups"]) if data["backups"] else ""
            ),
        )
        return True

    def run(self, screen):
        screen.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if not self.store.pending():
            state = onboarding.current_state(self.store)
            if self.setup_only or not (state or {}).get("settings", {}).get(
                "onboarding_complete", False
            ):
                if not self.setup(screen) or self.setup_only:
                    return
        try:
            self.refresh()
        except (Error, OSError) as exc:
            self.show_error(screen, exc)
        while True:
            self.draw(screen)
            key = screen.get_wch()
            if key in ("q", "\x1b"):
                return
            height, width = screen.getmaxyx()
            if height < 14 or width < 72:
                continue
            try:
                self.handle(screen, key)
            except (Error, OSError) as exc:
                self.show_error(screen, exc)

    def show_error(self, screen, error):
        details = getattr(error, "details", {})
        message = (
            str(error)
            + "\n"
            + "\n".join(f"{key}: {value}" for key, value in details.items())
        )
        self.notice = f"{getattr(error, 'code', 'IO_ERROR')}: {error}"
        self.modal(screen, "Operation failed", message)


def launch(store, offline=False, setup_only=False):
    require(
        sys.stdin.isatty() and sys.stdout.isatty(),
        "INVALID_ARGUMENT",
        "TUI requires an interactive terminal; use CLI commands for scripts",
    )
    try:
        curses.wrapper(Browser(store, offline, setup_only).run)
    except KeyboardInterrupt:
        # curses.wrapper restores the terminal before reporting an interrupted write.
        if store.pending():
            raise Error(
                "RECOVERY_REQUIRED",
                "Interrupted write; run doctor --recover --yes before retrying",
                4,
            )
    except curses.error as exc:
        raise Error(
            "TUI_ERROR",
            "Cannot initialize terminal; check TERM and terminal capabilities",
            5,
        ) from exc
    return 0
