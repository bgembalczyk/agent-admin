"""Read Git objects without checkout, hooks, filters, LFS or submodules."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
from urllib.parse import urlsplit

from .errors import Error, require
from .validation import (
    MAX_BYTES,
    MAX_FILES,
    copy_tree,
    disjoint,
    metadata,
    relative_path,
    validate,
)


def git(*arguments, cwd=None):
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *map(str, arguments)],
            cwd=cwd,
            env=environment,
            capture_output=True,
            timeout=120,
        )
    except FileNotFoundError as exc:
        raise Error("GIT_ERROR", "Git is not installed", 6) from exc
    except subprocess.TimeoutExpired as exc:
        raise Error("NETWORK_ERROR", "Git operation timed out", 6) from exc
    require(
        result.returncode == 0,
        "GIT_ERROR",
        "Git operation failed; check repository access and ref",
        6,
    )
    return result.stdout


def source_spec(source, subdir=None, ref=None):
    if "://" not in source:
        require(
            subdir is None and ref is None,
            "INVALID_ARGUMENT",
            "--path and --ref require a Git URL",
        )
        return {"kind": "local", "path": str(Path(source).expanduser().resolve())}
    url = urlsplit(source)
    require(
        url.scheme in ("https", "ssh") and url.hostname and url.path.endswith(".git"),
        "INVALID_ARGUMENT",
        "Use an HTTPS or ssh:// Git URL ending in .git",
    )
    require(
        url.password is None
        and not url.query
        and not url.fragment
        and (url.scheme == "ssh" or url.username is None),
        "INVALID_ARGUMENT",
        "Credentials and tokens are not allowed in repository URLs",
    )
    require(not ref or not ref.startswith("-"), "INVALID_ARGUMENT", "Invalid Git ref")
    return {
        "kind": "git",
        "url": source,
        "subdir": relative_path(subdir or ".").as_posix(),
        "ref": ref,
    }


@contextmanager
def read_source(spec, offline=False, library=None, updating=False):
    """Yield an immutable staging snapshot and resolved source metadata."""
    require(
        spec["kind"] in ("local", "git"),
        "NO_UPSTREAM",
        "This skill is centrally managed; edit its library files directly",
        3,
    )
    with tempfile.TemporaryDirectory(prefix="skills-admin-") as temporary:
        base = Path(temporary)
        resolved = dict(spec)
        mismatch_code = "NAME_CONFLICT" if updating else "INVALID_SKILL"
        if spec["kind"] == "local":
            original = Path(spec["path"])
            require(
                original.is_dir(),
                "NOT_FOUND",
                "Source directory does not exist",
                3,
                path=str(original),
            )
            if library:
                disjoint(original, library)
            info = validate(original, mismatch_code=mismatch_code)
            skill = base / info["name"]
            copy_tree(original, skill)
            require(
                validate(skill)["hash"] == info["hash"],
                "LOCAL_CHANGES",
                "Source changed while copying",
                4,
            )
        else:
            require(not offline, "OFFLINE", "Git source requires network access", 6)
            repo = base / "repo"
            # shortcut: full bare clone per read; cache only when repository size warrants it.
            git("clone", "--bare", "--no-local", "--", spec["url"], repo)
            ref = spec.get("ref")
            if not ref:
                ref = git("symbolic-ref", "HEAD", cwd=repo).decode().strip()
            elif not ref.startswith("refs/") and not re.fullmatch(
                r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", ref
            ):
                branch = (
                    git(
                        "for-each-ref",
                        "--format=%(refname)",
                        f"refs/heads/{ref}",
                        cwd=repo,
                    )
                    .decode()
                    .splitlines()
                )
                tag = (
                    git(
                        "for-each-ref",
                        "--format=%(refname)",
                        f"refs/tags/{ref}",
                        cwd=repo,
                    )
                    .decode()
                    .splitlines()
                )
                branch = [name for name in branch if name == f"refs/heads/{ref}"]
                tag = [name for name in tag if name == f"refs/tags/{ref}"]
                require(
                    len(branch + tag) == 1,
                    "GIT_ERROR",
                    "Ref is missing or ambiguous; use refs/heads/... or refs/tags/...",
                    6,
                )
                ref = (branch + tag)[0]
            commit = (
                git(
                    "rev-parse",
                    "--verify",
                    "--end-of-options",
                    f"{ref}^{{commit}}",
                    cwd=repo,
                )
                .decode()
                .strip()
            )
            resolved.update(ref=ref, resolved_commit=commit)
            subdir = relative_path(spec["subdir"]).as_posix()
            prefix = "" if subdir == "." else subdir.rstrip("/") + "/"
            files, total = [], 0
            canonical_paths = {}
            objects = git("ls-tree", "-rz", "--long", commit, cwd=repo)
            for record in objects.split(b"\0"):
                if not record:
                    continue
                header, raw_path = record.split(b"\t", 1)
                try:
                    path = raw_path.decode("utf-8")
                except UnicodeError as exc:
                    raise Error("INVALID_SKILL", "Git paths must be UTF-8") from exc
                if not path.startswith(prefix):
                    continue
                rel = path[len(prefix) :]
                relative_path(rel)
                for part in [Path(rel), *Path(rel).parents]:
                    if part == Path("."):
                        continue
                    canonical = unicodedata.normalize("NFC", part.as_posix()).casefold()
                    require(
                        canonical_paths.get(canonical, part.as_posix())
                        == part.as_posix(),
                        "INVALID_SKILL",
                        "Git paths collide on macOS",
                        path=path,
                    )
                    canonical_paths[canonical] = part.as_posix()
                if ".git" in Path(rel).parts:
                    continue
                mode, kind, object_id, size = header.split()
                require(
                    kind == b"blob" and mode in (b"100644", b"100755"),
                    "INVALID_SKILL",
                    "Git symlinks and submodules are not allowed",
                    path=path,
                )
                total += int(size)
                files.append((rel, object_id.decode(), mode == b"100755"))
                require(
                    total <= MAX_BYTES and len(files) <= MAX_FILES,
                    "INVALID_SKILL",
                    "Git skill exceeds size or file limit",
                )
            selected = base / "selected"
            selected.mkdir()
            for rel, object_id, executable in files:
                destination = selected / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(git("cat-file", "blob", object_id, cwd=repo))
                destination.chmod(0o755 if executable else 0o644)
            directory_name = (
                Path(subdir).name
                if subdir != "."
                else urlsplit(spec["url"]).path.rsplit("/", 1)[-1][:-4]
            )
            info = metadata(
                selected, expected_name=directory_name, mismatch_code=mismatch_code
            )
            skill = base / "skills" / info["name"]
            skill.parent.mkdir()
            selected.rename(skill)
            validate(skill)
        yield skill, resolved
