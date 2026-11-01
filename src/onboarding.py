"""Explicit first-run choices and atomic adoption of existing skill directories."""

from copy import deepcopy
import os
from pathlib import Path

from . import agents, library
from .errors import Error, require
from .storage import now
from .validation import disjoint, signature, valid_name, validate


def walk_error(error):
    raise error


def current_state(store):
    store.ready()
    if not store.path.exists():
        return None
    with store.locked():
        store.ready()
        return deepcopy(store.state)


def candidates(state):
    configured = (state or {}).get("agents", {})
    found = {
        name: config
        for name, config in agents.defaults().items()
        if agents.evidence(name)
    }
    found.update(configured)
    locked = {record["agent"] for record in (state or {}).get("deployments", [])}
    return [
        {"id": name, "config": config, "locked": name in locked}
        for name, config in sorted(found.items())
    ]


def inventory(store, configs, state=None):
    entries = {}
    for agent, config in sorted(configs.items()):
        for root in agents.skill_roots(agent, config):
            try:
                disjoint(root, store.home)
                if not root.is_dir():
                    continue
                for base, dirs, files in os.walk(
                    root,
                    followlinks=False,
                    onerror=walk_error,
                ):
                    base = Path(base)
                    dirs[:] = [
                        name
                        for name in dirs
                        if not name.startswith(".") and name != "__pycache__"
                    ]
                    targets = []
                    if base != root and "SKILL.md" in files:
                        targets.append(base)
                        dirs[:] = []
                    else:
                        for name in dirs[:]:
                            path = base / name
                            if path.is_symlink():
                                if (path / "SKILL.md").exists():
                                    targets.append(path)
                                dirs.remove(name)
                    for target in targets:
                        key = str(target)
                        owner = {"agent": agent, "root": str(root)}
                        if key in entries:
                            if owner not in entries[key]["owners"]:
                                entries[key]["owners"].append(owner)
                            continue
                        item = {
                            "id": key,
                            "target": key,
                            "name": target.name,
                            "owners": [owner],
                            "hash": None,
                            "signature": None,
                            "error": None,
                            "managed": False,
                        }
                        try:
                            info = validate(target.resolve(), target.name)
                            item.update(
                                name=info["name"],
                                hash=info["hash"],
                                description=info["description"],
                                signature=signature(target),
                            )
                            records = [
                                record
                                for record in (state or {}).get("deployments", [])
                                if record["target"] == key
                            ]
                            item["managed"] = (
                                bool(records)
                                and target.is_symlink()
                                and target.resolve() == store.skills / info["name"]
                            )
                        except (Error, OSError) as exc:
                            item["error"] = str(exc)
                        entries[key] = item
            except (Error, OSError) as exc:
                key = str(root)
                entries.setdefault(
                    key,
                    {
                        "id": key,
                        "target": key,
                        "name": root.name,
                        "owners": [{"agent": agent, "root": key}],
                        "hash": None,
                        "signature": None,
                        "error": str(exc),
                        "managed": False,
                    },
                )
    rows = sorted(entries.values(), key=lambda item: (item["name"], item["target"]))
    for item in rows:
        matches = [
            other
            for other in rows
            if other["name"] == item["name"]
            and other["hash"] == item["hash"]
            and item["hash"]
        ]
        item["duplicates"] = len(matches)
        item["conflict"] = (
            len(
                {
                    other["hash"]
                    for other in rows
                    if other["name"] == item["name"] and other["hash"]
                }
            )
            > 1
        )
        item["library_conflict"] = False
        if item["hash"] and item["name"] in (state or {}).get("skills", {}):
            try:
                central_hash = validate(store.skills / item["name"], item["name"])[
                    "hash"
                ]
                item["library_conflict"] = central_hash != item["hash"]
            except (Error, OSError) as exc:
                item["error"] = str(exc)
    return rows


def plan(store, configs, auto_add, selected, reviewed):
    """Recheck every selected entry under the writer lock before applying choices."""
    store.ready()
    state = (
        deepcopy(store.state) if store.state is not None else library.initial_state()
    )
    for record in state["deployments"]:
        require(
            record["agent"] in configs,
            "TARGET_CONFLICT",
            "An agent with managed deployments cannot be excluded; undeploy first",
            4,
            agent=record["agent"],
        )
    for name, config in configs.items():
        require(valid_name(name), "INVALID_ARGUMENT", "Invalid agent ID")
        require(
            str(Path(config["global_path"]).resolve()) == config["global_resolved"],
            "TARGET_CONFLICT",
            "Agent root changed since review",
            4,
            agent=name,
        )
        disjoint(config["global_resolved"], store.home)
    live = {item["id"]: item for item in inventory(store, configs, state)}
    versions = {}
    actions, changes = [], []
    for key in sorted(set(selected)):
        item = live.get(key)
        before = reviewed.get(key)
        require(
            item and before and not item["error"] and not item["library_conflict"],
            "TARGET_CONFLICT",
            "Skill is unavailable or conflicts with the library",
            4,
            path=key,
        )
        require(
            (item["hash"], item["signature"]) == (before["hash"], before["signature"]),
            "LOCAL_CHANGES",
            "Skill changed after review; rescan before importing",
            4,
            path=key,
        )
        name, digest = item["name"], item["hash"]
        require(
            name not in versions or versions[name] == digest,
            "NAME_CONFLICT",
            "Choose only one content version per skill name; leave other versions unmanaged",
            4,
            skill=name,
        )
        versions[name] = digest
        if item["managed"]:
            continue
        target = Path(item["target"])
        central = store.skills / name
        if not (target.is_symlink() and target.resolve() == central):
            disjoint(target, central)
        if name not in state["skills"]:
            require(
                not central.exists() and not central.is_symlink(),
                "NAME_CONFLICT",
                "An untracked library directory occupies this name",
                4,
                skill=name,
            )
            source = {"kind": "managed", "path": str(target), "origins": []}
            state["skills"][name] = {
                "description": item["description"],
                "source": source,
                "imported_hash": digest,
                "installed_at": now(),
                "updated_at": now(),
            }
            changes.append(
                {
                    "target": central,
                    "source": target.resolve(),
                    "expected_signature": "dir:" + digest,
                    "expected_old_signature": None,
                }
            )
            actions.append(
                library.action(
                    "centralize", central, f"import {name} once into the library"
                )
            )
        source = state["skills"][name]["source"]
        if source["kind"] == "local" and Path(source["path"]).absolute() == target:
            source = {"kind": "managed", "path": str(target), "origins": []}
            state["skills"][name]["source"] = source
        if source["kind"] == "managed":
            source.setdefault("origins", []).append(str(target))
        previous = [
            record for record in state["deployments"] if record["target"] == str(target)
        ]
        owner = next(
            (
                owner
                for owner in item["owners"]
                if previous and owner["agent"] == previous[0]["agent"]
            ),
            item["owners"][0],
        )
        state["deployments"] = [
            record for record in state["deployments"] if record["target"] != str(target)
        ]
        state["deployments"].append(
            {
                "skill": name,
                "agent": owner["agent"],
                "scope": "global",
                "project_root": None,
                "target": str(target),
                "root": owner["root"],
                "mode": "symlink",
                "deployed_hash": digest,
                "deployed_at": now(),
            }
        )
        changes.append(
            {
                "target": target,
                "link": central,
                "expected_old_signature": item["signature"],
            }
        )
        actions.append(
            library.action(
                "link",
                target,
                f"replace this selected skill with a symlink to {central}; preserve the original in backup",
            )
        )
    state["agents"] = deepcopy(configs)
    selected_ids = set(configs)
    detected_ids = {item["id"] for item in candidates(store.state)}
    state["settings"] = {
        **state.get("settings", {}),
        "onboarding_complete": True,
        "auto_add_agents": bool(auto_add),
        "excluded_agents": sorted(detected_ids - selected_ids),
    }
    actions.insert(
        0,
        library.action(
            "configure",
            store.path,
            f"manage agents: {', '.join(sorted(configs)) or '(none)'}; automatically add new agents: {'yes' if auto_add else 'no'}",
        ),
    )
    return state, changes, library.result(actions, dry_run=True)


def apply(store, configs, auto_add, selected, reviewed, dry_run=False):
    state, changes, result = plan(store, configs, auto_add, selected, reviewed)
    backups = []
    if not dry_run:
        backups = store.commit_batch(state, changes)
    return {**result, "changed": not dry_run, "dry_run": dry_run, "backups": backups}
