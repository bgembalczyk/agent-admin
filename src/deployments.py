"""Explicit agent scopes and ownership-aware filesystem deployments."""

from copy import deepcopy
from pathlib import Path

from .errors import Error, require
from .library import action, confirmation, result, skill_info
from .storage import now
from .validation import disjoint, fingerprint, relative_path, valid_name


def context(store, agent, project=None):
    require(
        agent in store.state["agents"], "NOT_FOUND", "Unknown agent", 3, agent=agent
    )
    config = store.state["agents"][agent]
    if project:
        project_root = Path(project).expanduser().resolve()
        require(
            project_root.is_dir(),
            "NOT_FOUND",
            "Project directory does not exist",
            3,
            path=str(project_root),
        )
        require(
            config.get("project_path") is not None,
            "INVALID_ARGUMENT",
            "Agent has no project skill directory",
        )
        root = project_root / relative_path(config["project_path"])
        require(
            root.resolve().is_relative_to(project_root),
            "TARGET_CONFLICT",
            "Project skills directory escapes project",
            4,
        )
        scope = "project"
    else:
        project_root = None
        root = Path(config["global_path"])
        require(
            str(root.resolve()) == config.get("global_resolved", str(root.resolve())),
            "TARGET_CONFLICT",
            "Agent directory symlink changed; configure its path again",
            4,
            path=str(root),
        )
        scope = "global"
    disjoint(root, store.home)
    return {
        "agent": agent,
        "scope": scope,
        "project_root": str(project_root) if project_root else None,
    }, root.resolve()


def record_for(store, key, name):
    return next(
        (
            d
            for d in store.state["deployments"]
            if d["skill"] == name and all(d.get(k) == v for k, v in key.items())
        ),
        None,
    )


def status_one(store, key, root, name):
    require(valid_name(name), "INVALID_ARGUMENT", "Invalid skill name")
    target = root / name
    record = record_for(store, key, name)
    library_path = store.skills / name
    data = {
        "name": name,
        **key,
        "target": str(target),
        "mode": record["mode"] if record else None,
        "library_modified": None,
        "managed_by": [
            {
                "agent": d["agent"],
                "scope": d["scope"],
                "project_root": d["project_root"],
            }
            for d in store.state["deployments"]
            if d["target"] == str(target)
        ],
    }
    library_hash = None
    if name in store.state["skills"]:
        try:
            library_hash = skill_info(store, name)["hash"]
            data["library_modified"] = (
                library_hash != store.state["skills"][name]["imported_hash"]
            )
        except (Error, OSError) as exc:
            data["library_error"] = str(exc)
    if record is None:
        state = "unmanaged" if target.exists() or target.is_symlink() else "absent"
    elif record["target"] != str(target):
        state = "conflict"
    elif not target.exists() and not target.is_symlink():
        state = "missing"
    elif record["mode"] == "symlink":
        state = (
            "managed"
            if target.is_symlink()
            and target.resolve() == library_path.resolve()
            and library_hash
            else "conflict"
        )
    elif target.is_symlink() or not target.is_dir():
        state = "conflict"
    else:
        try:
            actual = fingerprint(target)
            state = (
                "modified"
                if actual != record["deployed_hash"]
                else "outdated"
                if actual != library_hash
                else "managed"
            )
        except (Error, OSError) as exc:
            state = "conflict"
            data["target_error"] = str(exc)
    return {**data, "state": state}


def status(store, agent, project=None, name=None):
    key, root = context(store, agent, project)
    names = (
        {name}
        if name
        else set(store.state["skills"])
        | {
            d["skill"]
            for d in store.state["deployments"]
            if all(d.get(k) == v for k, v in key.items())
        }
    )
    if not name and root.is_dir():
        names.update(
            p.name
            for p in root.iterdir()
            if not p.name.startswith(".") and valid_name(p.name)
        )
    return [status_one(store, key, root, n) for n in sorted(names)]


def deploy(
    store,
    command,
    name,
    agent,
    project=None,
    mode="copy",
    replace=False,
    yes=False,
    dry_run=False,
):
    key, root = context(store, agent, project)
    require(valid_name(name), "INVALID_ARGUMENT", "Invalid skill name")
    target = root / name
    item = status_one(store, key, root, name)
    previous = record_for(store, key, name)
    require(
        item["state"] not in ("unmanaged", "conflict"),
        "TARGET_CONFLICT",
        "Target is not managed by skills-admin or was replaced",
        4,
        path=str(target),
        managed_by=item["managed_by"],
    )
    collision = next(
        (
            d
            for d in store.state["deployments"]
            if d["target"] == str(target) and d is not previous
        ),
        None,
    )
    require(
        collision is None,
        "TARGET_CONFLICT",
        "Another agent or scope already manages this target",
        4,
        path=str(target),
    )
    if item["state"] == "modified":
        require(
            replace,
            "LOCAL_CHANGES",
            "Deployment has local changes; use --replace --yes",
            4,
            path=str(target),
        )
        confirmation(yes, dry_run)
    if command == "undeploy":
        confirmation(yes, dry_run)
        if not previous:
            return result(dry_run=dry_run, skill=name)
        state = deepcopy(store.state)
        state["deployments"].remove(previous)
        actions = [action("undeploy", target, "remove managed deployment")]
        backup = store.commit(state, target=target) if not dry_run else None
        return result(actions, dry_run, skill=name, backup=backup)
    info = skill_info(store, name)
    require(
        not previous or previous["mode"] == mode,
        "TARGET_CONFLICT",
        "Undeploy before changing deployment mode",
        4,
    )
    if item["state"] == "managed":
        return result(dry_run=dry_run, skill=name)
    source = store.skills / name
    disjoint(source, target)
    actions = [action("deploy", target, f"deploy skill using {mode}")]
    backup = None
    if not dry_run:
        state = deepcopy(store.state)
        if previous:
            state["deployments"].remove(previous)
        state["deployments"].append(
            {
                "skill": name,
                **key,
                "target": str(target),
                "mode": mode,
                "deployed_hash": info["hash"],
                "deployed_at": now(),
            }
        )
        backup = store.commit(
            state,
            target=target,
            source=source if mode == "copy" else None,
            link=source if mode == "symlink" else None,
        )
    return result(
        actions, dry_run, skill=name, target=str(target), mode=mode, backup=backup
    )
