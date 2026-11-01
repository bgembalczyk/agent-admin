"""Keyboard-driven terminal interface using the same operations as the CLI."""

import curses
from pathlib import Path
import sys
import textwrap

from .cli import execute, parser
from . import deployments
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
    def __init__(self, store, offline=False):
        self.store = store
        self.offline = offline
        self.agent = None
        self.agents = []
        self.project = None
        self.mode = "copy"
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
            "j/k: move  Enter: preview  /: filter  a: agent  p: project  m: mode",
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
        elif key == "m":
            self.mode = "symlink" if self.mode == "copy" else "copy"
            self.notice = (
                "Symlinks expose library edits immediately."
                if self.mode == "symlink"
                else "Copies change only when deployed again."
            )
        elif key in ("?", "h"):
            self.modal(
                screen,
                "Keyboard help",
                "j/k or arrows: select a skill\nEnter: preview SKILL.md\n/: filter; clear with Ctrl-U\na: next configured agent\nA: detect and register missing agents\np: project path; empty for global\nm: copy/symlink deployment mode\ni: install local folder or Git URL\nb: adopt one local skill\nd: deploy selected skill\nx: undeploy selected skill\nu: update library from source\nc: check upstream updates\nf: diff library against upstream\nD: remove selected library skill\nr: refresh files and agent configuration\n!: diagnose library\nR: recover an interrupted operation\nq: quit\n\nChanges require review and y to confirm. Conflicts are never overwritten. Advanced replacement flags remain available in the CLI.",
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

    def run(self, screen):
        screen.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        if not self.store.path.exists() and not self.store.pending():
            self.apply(screen, ["init"])
            if not self.store.path.exists():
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


def launch(store, offline=False):
    require(
        sys.stdin.isatty() and sys.stdout.isatty(),
        "INVALID_ARGUMENT",
        "TUI requires an interactive terminal; use CLI commands for scripts",
    )
    try:
        curses.wrapper(Browser(store, offline).run)
    except KeyboardInterrupt:
        pass  # curses.wrapper restores the terminal even when an operation is interrupted.
    except curses.error as exc:
        raise Error(
            "TUI_ERROR",
            "Cannot initialize terminal; check TERM and terminal capabilities",
            5,
        ) from exc
    return 0
