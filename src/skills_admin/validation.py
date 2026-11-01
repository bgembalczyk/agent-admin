"""Skill validation, bounded file reads and deterministic fingerprints."""

import hashlib
import os
from pathlib import Path
import re
import stat
import unicodedata

import yaml

from .errors import Error, require

MAX_BYTES = 100 * 1024 * 1024
MAX_FILES = 10_000
MAX_MARKDOWN = 1024 * 1024
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def valid_name(value):
    return isinstance(value, str) and len(value) <= 64 and bool(NAME.fullmatch(value))


class SkillLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        require(
            not self.check_event(yaml.AliasEvent),
            "INVALID_SKILL",
            "YAML aliases are not allowed",
        )
        self.depth = getattr(self, "depth", 0) + 1
        require(self.depth <= 32, "INVALID_SKILL", "YAML nesting exceeds 32 levels")
        try:
            return super().compose_node(parent, index)
        finally:
            self.depth -= 1

    def construct_mapping(self, node, deep=False):
        keys = set()
        for key, _ in node.value:
            value = self.construct_object(key, deep=True)
            require(
                isinstance(value, str), "INVALID_SKILL", "YAML keys must be strings"
            )
            require(value not in keys, "INVALID_SKILL", "Duplicate YAML key", key=value)
            keys.add(value)
        return super().construct_mapping(node, deep=deep)


def read_bytes(path, limit=MAX_BYTES):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(
            stat.S_ISREG(os.fstat(stream.fileno()).st_mode),
            "INVALID_SKILL",
            "Expected a regular file",
            path=str(path),
        )
        data = stream.read(limit + 1)
    require(
        len(data) <= limit, "INVALID_SKILL", "File exceeds size limit", path=str(path)
    )
    return data


def tree(root, include_git=False):
    """Return sorted (relative path, kind, executable, content) records."""
    root = Path(root)
    require(
        root.is_dir() and not root.is_symlink(),
        "INVALID_SKILL",
        "Expected a real skill directory",
        path=str(root),
    )
    records, names = [], set()
    total = count = 0

    def walk_error(error):
        raise error

    for base, dirs, files in os.walk(root, followlinks=False, onerror=walk_error):
        dirs[:] = [name for name in dirs if include_git or name != ".git"]
        for name in dirs + [name for name in files if include_git or name != ".git"]:
            path = Path(base) / name
            rel = path.relative_to(root).as_posix()
            canonical = unicodedata.normalize("NFC", rel).casefold()
            require(
                canonical not in names,
                "INVALID_SKILL",
                "File names collide on macOS",
                path=rel,
            )
            names.add(canonical)
            mode = path.lstat().st_mode
            require(
                stat.S_ISDIR(mode) or stat.S_ISREG(mode),
                "INVALID_SKILL",
                "Symlinks and special files are not allowed",
                path=str(path),
            )
            if stat.S_ISDIR(mode):
                records.append((rel, "dir", False, b""))
            else:
                count += 1
                require(count <= MAX_FILES, "INVALID_SKILL", "Too many files")
                data = read_bytes(path, MAX_BYTES - total)
                total += len(data)
                records.append((rel, "file", bool(mode & 0o111), data))
    return sorted(records)


def fingerprint(root, include_git=False):
    digest = hashlib.sha256()
    for rel, kind, executable, data in tree(root, include_git):
        for item in (rel.encode(), kind.encode(), b"1" if executable else b"0", data):
            digest.update(len(item).to_bytes(8, "big"))
            digest.update(item)
    return "sha256:" + digest.hexdigest()


def metadata(root, expected_name=None, mismatch_code="INVALID_SKILL"):
    path = Path(root) / "SKILL.md"
    require(
        path.exists(),
        "INVALID_SKILL",
        "SKILL.md is missing; select one skill with --path",
        path=str(path),
    )
    require(
        not path.is_symlink(),
        "INVALID_SKILL",
        "SKILL.md must not be a symlink",
        path=str(path),
    )
    try:
        content = read_bytes(path, MAX_MARKDOWN).decode("utf-8")
        lines = content.splitlines()
        require(
            lines and lines[0] == "---",
            "INVALID_SKILL",
            "SKILL.md must start with YAML frontmatter",
        )
        end = lines.index("---", 1)
        data = yaml.load("\n".join(lines[1:end]), Loader=SkillLoader)
    except (UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise Error(
            "INVALID_SKILL", "Invalid UTF-8 or YAML frontmatter", path=str(path)
        ) from exc
    require(isinstance(data, dict), "INVALID_SKILL", "Frontmatter must be a mapping")
    name = data.get("name")
    require(
        valid_name(name),
        "INVALID_SKILL",
        "Invalid skill name (1-64 lowercase letters, digits and single hyphens)",
    )
    require(
        name == (expected_name or Path(root).name),
        mismatch_code,
        "Skill name must match its directory",
        4 if mismatch_code == "NAME_CONFLICT" else 2,
        name=name,
    )
    description = data.get("description")
    require(
        isinstance(description, str)
        and bool(description.strip())
        and len(description) <= 1024,
        "INVALID_SKILL",
        "Description must be nonempty text, at most 1024 characters",
    )
    for key, limit in (
        ("license", None),
        ("compatibility", 500),
        ("allowed-tools", None),
    ):
        if key in data:
            require(isinstance(data[key], str), "INVALID_SKILL", f"{key} must be text")
            if limit:
                require(
                    0 < len(data[key]) <= limit,
                    "INVALID_SKILL",
                    f"{key} must contain 1-{limit} characters",
                )
    if "metadata" in data:
        value = data["metadata"]
        require(
            isinstance(value, dict)
            and all(
                isinstance(k, str) and isinstance(v, str) for k, v in value.items()
            ),
            "INVALID_SKILL",
            "metadata must map strings to strings",
        )
    return {
        "name": name,
        "description": description,
        "metadata": data,
        "content": content,
    }


def validate(root, expected_name=None, mismatch_code="INVALID_SKILL"):
    digest = fingerprint(root)
    result = metadata(root, expected_name, mismatch_code)
    result["hash"] = digest
    return result


def copy_tree(source, target):
    """Copy only validated records; never carry links or privileged mode bits."""
    records = tree(source)
    target.mkdir(mode=0o700)
    for rel, kind, executable, data in records:
        path = target / rel
        if kind == "dir":
            path.mkdir(exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                os.fchmod(stream.fileno(), 0o755 if executable else 0o644)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())


def signature(path):
    path = Path(path)
    if path.is_symlink():
        return "link:" + os.readlink(path)
    if not path.exists():
        return None
    if path.is_dir():
        return "dir:" + fingerprint(path, include_git=True)
    return "file:" + hashlib.sha256(read_bytes(path)).hexdigest()


def relative_path(value):
    path = Path(value)
    require(
        not path.is_absolute() and ".." not in path.parts,
        "INVALID_ARGUMENT",
        "Expected a relative path without '..'",
        path=str(value),
    )
    return path


def disjoint(first, second):
    a, b = Path(first).resolve(), Path(second).resolve()
    require(
        not (a.is_relative_to(b) or b.is_relative_to(a)),
        "TARGET_CONFLICT",
        "Source and target directories must not overlap",
        4,
        source=str(a),
        target=str(b),
    )
