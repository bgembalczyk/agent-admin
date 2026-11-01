"""Library operations; importing never deploys to an agent."""

from copy import deepcopy

from .agents import agent_config, defaults, evidence
from .errors import require
from .sources import read_source, source_spec
from .storage import now
from .validation import disjoint, valid_name, validate


def result(actions=(), dry_run=False, **data):
    return {
        **data,
        "changed": bool(actions) and not dry_run,
        "dry_run": dry_run,
        "actions": list(actions),
    }


def confirmation(yes, dry_run):
    require(yes or dry_run, "CONFIRMATION_REQUIRED", "This operation requires --yes")


def action(kind, path, reason):
    return {"type": kind, "path": str(path), "reason": reason}


def initial_state(selected=(), auto_add=False):
    profiles = defaults()
    require(
        all(name in profiles for name in selected),
        "INVALID_ARGUMENT",
        "Unknown built-in agent",
    )
    return {
        "schema_version": 1,
        "agents": {name: profiles[name] for name in selected},
        "skills": {},
        "deployments": [],
        "settings": {
            "onboarding_complete": False,
            "auto_add_agents": auto_add,
            "excluded_agents": [],
        },
    }


def initialize(store, dry_run=False, selected=(), auto_add=False):
    store.ready()
    if store.state is not None:
        return result(dry_run=dry_run, home=str(store.home))
    state = initial_state(selected, auto_add)
    actions = [action("init", store.home, "initialize library")]
    if not dry_run:
        store.commit(state)
    return result(actions, dry_run, home=str(store.home))


def discover_agents(store, dry_run=False):
    state = deepcopy(store.state)
    actions, detected, added = [], [], []
    for name, config in defaults().items():
        if not evidence(name):
            continue
        detected.append(name)
        if name in state.get("settings", {}).get("excluded_agents", []):
            continue
        if name not in state["agents"]:
            disjoint(config["global_resolved"], store.home)
            state["agents"][name] = config
            actions.append(
                action(
                    "register-agent",
                    config["global_path"],
                    f"register detected agent {name}",
                )
            )
            added.append(name)
    if actions and not dry_run:
        store.commit(state)
    return result(actions, dry_run, detected=sorted(detected), added=sorted(added))


def auto_discover(store):
    if (
        store.state
        and store.state.get("settings", {}).get("auto_add_agents", False)
        and not store.pending()
    ):
        return discover_agents(store)
    return result()


def configure_agent(
    store, command, name, global_path, project_path=None, dry_run=False
):
    require(valid_name(name), "INVALID_ARGUMENT", "Invalid agent ID")
    agents = store.state["agents"]
    if command == "add":
        require(name not in agents, "NAME_CONFLICT", "Agent ID already exists", 4)
    else:
        require(name in agents, "NOT_FOUND", "Unknown agent", 3, agent=name)
        require(
            not any(d["agent"] == name for d in store.state["deployments"]),
            "TARGET_CONFLICT",
            "Undeploy this agent's skills before changing its paths",
            4,
        )
    config = agent_config(global_path, project_path)
    disjoint(config["global_resolved"], store.home)
    actions = (
        []
        if config == agents.get(name)
        else [action(command, config["global_path"], "configure agent")]
    )
    if actions and not dry_run:
        state = deepcopy(store.state)
        state["agents"][name] = config
        store.commit(state)
    return result(actions, dry_run, agent=name, **config)


def skill_info(store, name, content=False):
    require(valid_name(name), "INVALID_ARGUMENT", "Invalid skill name")
    require(
        name in store.state["skills"], "NOT_FOUND", "Skill not found", 3, skill=name
    )
    root = store.skills / name
    current = validate(root, name)
    info = {**current, **store.state["skills"][name]}
    # Display current metadata rather than the last-import snapshot.
    info.update(
        name=name,
        description=current["description"],
        hash=current["hash"],
        path=str(root),
    )
    info["library_modified"] = current["hash"] != info["imported_hash"]
    if not content:
        info.pop("content")
    return info


def install(store, source, subdir=None, ref=None, dry_run=False, offline=False):
    spec = source_spec(source, subdir, ref)
    with read_source(spec, offline, store.home) as (root, resolved):
        info = validate(root)
        name = info["name"]
        target = store.skills / name
        previous = store.state["skills"].get(name)
        if previous:

            def identity(item):
                return {k: v for k, v in item.items() if k != "resolved_commit"}

            require(
                identity(previous["source"]) == identity(resolved)
                and skill_info(store, name)["hash"] == info["hash"],
                "NAME_CONFLICT",
                "Skill name already exists with different content or source; use update",
                4,
                skill=name,
            )
            return result(dry_run=dry_run, skill=name)
        require(
            not target.exists() and not target.is_symlink(),
            "NAME_CONFLICT",
            "Untracked directory occupies the library path",
            4,
            path=str(target),
        )
        actions = [action("install", target, "import skill into library")]
        backup = None
        if not dry_run:
            state = deepcopy(store.state)
            state["skills"][name] = {
                "description": info["description"],
                "source": resolved,
                "imported_hash": info["hash"],
                "installed_at": now(),
                "updated_at": now(),
            }
            backup = store.commit(state, target=target, source=root)
        return result(
            actions,
            dry_run,
            skill=name,
            hash=info["hash"],
            source=resolved,
            backup=backup,
        )


def remove(store, name, yes=False, dry_run=False):
    skill_info(store, name)
    confirmation(yes, dry_run)
    require(
        not any(d["skill"] == name for d in store.state["deployments"]),
        "TARGET_CONFLICT",
        "Undeploy the skill before removing it",
        4,
        skill=name,
    )
    target = store.skills / name
    actions = [action("remove", target, "remove library skill")]
    backup = None
    if not dry_run:
        state = deepcopy(store.state)
        del state["skills"][name]
        backup = store.commit(state, target=target)
    return result(actions, dry_run, skill=name, backup=backup)


def compare_trees(left, right):
    import difflib
    from .validation import tree

    first = (
        {p: (kind, executable, data) for p, kind, executable, data in tree(left)}
        if left.is_dir()
        else {}
    )
    second = (
        {p: (kind, executable, data) for p, kind, executable, data in tree(right)}
        if right.is_dir()
        else {}
    )
    changes = []
    for path in sorted(first.keys() | second.keys()):
        a, b = first.get(path), second.get(path)
        if a == b:
            continue
        item = {
            "path": path,
            "change": "added" if a is None else "removed" if b is None else "modified",
        }
        try:
            atext = a[2].decode("utf-8") if a else ""
            btext = b[2].decode("utf-8") if b else ""
            if "\0" in atext + btext:
                item["binary"] = True
            else:
                item["patch"] = "".join(
                    difflib.unified_diff(
                        atext.splitlines(keepends=True),
                        btext.splitlines(keepends=True),
                        fromfile=f"library/{path}",
                        tofile=f"comparison/{path}",
                    )
                )
        except UnicodeError:
            item["binary"] = True
        changes.append(item)
    return changes


def upstream(
    store, command, name, offline=False, dry_run=False, discard_local=False, yes=False
):
    current = skill_info(store, name)
    with read_source(current["source"], offline, store.home, updating=True) as (
        root,
        resolved,
    ):
        incoming = validate(root)
        require(
            incoming["name"] == name,
            "NAME_CONFLICT",
            "Upstream skill was renamed; install it separately",
            4,
        )
        changed = incoming["hash"] != current["hash"]
        if command == "check":
            return {
                "skill": name,
                "update_available": incoming["hash"] != current["imported_hash"],
                "library_modified": current["library_modified"],
                "source": resolved,
                "previous_commit": current["source"].get("resolved_commit"),
            }
        if command == "diff":
            return {"skill": name, "files": compare_trees(store.skills / name, root)}
        if current["library_modified"]:
            require(
                discard_local,
                "LOCAL_CHANGES",
                "Library contains local changes; use --discard-local --yes to preserve a backup and replace them",
                4,
            )
            confirmation(yes, dry_run)
        old = store.state["skills"][name]
        metadata_changed = (
            old["source"] != resolved or old["imported_hash"] != incoming["hash"]
        )
        actions = (
            [action("update", store.skills / name, "refresh from source")]
            if changed or metadata_changed
            else []
        )
        backup = None
        if actions and not dry_run:
            state = deepcopy(store.state)
            state["skills"][name].update(
                description=incoming["description"],
                source=resolved,
                imported_hash=incoming["hash"],
                updated_at=now(),
            )
            backup = store.commit(
                state,
                target=store.skills / name if changed else None,
                source=root if changed else None,
            )
        affected = (
            [
                {
                    "target": d["target"],
                    "mode": d["mode"],
                    "effect": "live_content_changed"
                    if d["mode"] == "symlink"
                    else "redeploy_required",
                }
                for d in store.state["deployments"]
                if d["skill"] == name
            ]
            if changed
            else []
        )
        return result(
            actions,
            dry_run,
            skill=name,
            backup=backup,
            deployments=affected,
            source=resolved,
            previous_commit=current["source"].get("resolved_commit"),
        )
