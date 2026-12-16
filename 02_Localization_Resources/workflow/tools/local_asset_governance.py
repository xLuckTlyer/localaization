#!/usr/bin/env python3
"""Read-only registry validation, root resolution, inventory comparison, and path budget measurement."""

from __future__ import annotations

import fnmatch
import argparse
import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Any, Iterator

REGISTRY_NAME = "local_asset_roots.json"
WRITABLE_STATES = {"canonical", "migrating"}
STATES = {"unregistered", "planned", "migrating", "canonical", "drift-detected", "observe-only"}
LOCATOR_TYPES = {"worktree_branch", "environment", "sidecar", "project_relative"}
WINDOWS_EXTENDED_PREFIX = "\\\\?\\"
DEFAULT_PATH_BUDGET = 240
DEFAULT_MAX_PATH = 260
MAX_DIRECTORY_SEGMENT = 40


class GovernanceError(RuntimeError):
    pass


def workflow_root() -> Path:
    return Path(__file__).resolve().parent.parent


def repository_root() -> Path:
    return workflow_root().parent.parent


def registry_path() -> Path:
    return workflow_root() / REGISTRY_NAME


def _strict_relative(value: str, name: str) -> Path:
    if not isinstance(value, str) or not value:
        raise GovernanceError(f"{name} must be a non-empty relative path")
    path = PureWindowsPath(value)
    if path.is_absolute() or path.drive or path.root or any(part in {"", ".", ".."} for part in path.parts) or ":" in value:
        raise GovernanceError(f"{name} must be a strict relative path")
    return Path(*path.parts)


def _extended(path: str | os.PathLike[str]) -> str:
    """Return an extended-length path on Windows (idempotent); other OSes unchanged."""
    text = os.fspath(path)
    if os.name != "nt" or text.startswith(WINDOWS_EXTENDED_PREFIX):
        return text
    text = os.path.abspath(text)
    if text.startswith("\\\\"):
        return WINDOWS_EXTENDED_PREFIX + "UNC" + text[1:]
    if len(text) >= 2 and text[1] == ":":
        return WINDOWS_EXTENDED_PREFIX + text
    return text


def _absolute(path: str | os.PathLike[str]) -> str:
    text = os.path.abspath(os.fspath(path))
    if os.name == "nt":
        if text.startswith(WINDOWS_EXTENDED_PREFIX + "UNC\\"):
            text = "\\\\" + text[len(WINDOWS_EXTENDED_PREFIX + "UNC\\"):]
        elif text.startswith(WINDOWS_EXTENDED_PREFIX):
            text = text[len(WINDOWS_EXTENDED_PREFIX):]
    if len(text) > 3 and text.endswith(("\\", "/")):
        text = text.rstrip("\\/")
    return text


def _absolute_length(root_text: str, relative: str) -> int:
    prefix = root_text if root_text.endswith(("\\", "/")) else root_text + os.sep
    return len(prefix) + len(relative.replace("/", os.sep))


def _is_reparse_stat(result: os.stat_result) -> bool:
    attributes = getattr(result, "st_file_attributes", 0)
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) or stat.S_ISLNK(result.st_mode)


def _lstat_existing(path: str) -> os.stat_result | None:
    try:
        return os.lstat(_extended(path))
    except FileNotFoundError:
        return None


def _relative_to_root(root: str | os.PathLike[str], candidate: str | os.PathLike[str]) -> str:
    root_text = _absolute(root)
    candidate_text = _absolute(candidate)
    try:
        common = os.path.commonpath([os.path.normcase(root_text), os.path.normcase(candidate_text)])
    except ValueError as exc:
        raise GovernanceError("path escaped registered root") from exc
    if common != os.path.normcase(root_text):
        raise GovernanceError("path escaped registered root")
    if os.path.normcase(candidate_text) == os.path.normcase(root_text):
        return ""
    return os.path.relpath(candidate_text, root_text)


def _reject_reparse(root: str | os.PathLike[str], candidate: str | os.PathLike[str]) -> None:
    root_text = _absolute(root)
    relative = _relative_to_root(root_text, candidate)
    root_stat = _lstat_existing(root_text)
    if root_stat is not None and _is_reparse_stat(root_stat):
        raise GovernanceError("registered root is a reparse point")
    current = root_text
    traversed: list[str] = []
    for part in (item for item in relative.split(os.sep) if item):
        current = os.path.join(current, part)
        traversed.append(part)
        stat_result = _lstat_existing(current)
        if stat_result is None:
            break
        if _is_reparse_stat(stat_result):
            raise GovernanceError(f"reparse point rejected below registered root: {'/'.join(traversed)}")


def _walk_files(root: str | os.PathLike[str]) -> Iterator[tuple[str, str, os.stat_result]]:
    """Walk root without Path.resolve/os.path.lexists, using extended-length paths.

    Yields (root-relative POSIX path, local path, one stat result) and rejects any
    reparse point below the root with its relative path. This keeps deep Windows
    trees (>260) traversable without per-file resolve overhead.
    """
    root_text = _absolute(root)
    try:
        root_stat = os.lstat(_extended(root_text))
    except OSError as exc:
        raise GovernanceError(f"canonical root missing or not a directory: {root_text}: {exc}") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise GovernanceError(f"canonical root missing or not a directory: {root_text}")
    if _is_reparse_stat(root_stat):
        raise GovernanceError(f"registered root is a reparse point: {root_text}")
    pending: list[tuple[str, str]] = [(root_text, "")]
    while pending:
        directory, relative_dir = pending.pop()
        try:
            with os.scandir(_extended(directory)) as iterator:
                entries = sorted(iterator, key=lambda item: item.name)
            child_dirs: list[tuple[str, str]] = []
            for entry in entries:
                relative = f"{relative_dir}/{entry.name}" if relative_dir else entry.name
                try:
                    entry_stat = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    raise GovernanceError(f"cannot stat {relative}: {exc}") from exc
                if _is_reparse_stat(entry_stat):
                    raise GovernanceError(f"reparse point rejected below registered root: {relative}")
                if stat.S_ISDIR(entry_stat.st_mode):
                    child_dirs.append((entry.path, relative))
                elif stat.S_ISREG(entry_stat.st_mode):
                    yield relative, entry.path, entry_stat
        except OSError as exc:
            raise GovernanceError(f"cannot read directory {relative_dir or '.'}: {exc}") from exc
        pending.extend(reversed(child_dirs))


def load_registry(path: Path | None = None) -> dict[str, Any]:
    path = path or registry_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GovernanceError(f"registry is unreadable: {path}") from exc
    validate_registry(data)
    return data


def validate_registry(data: Any) -> None:
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise GovernanceError("registry schema_version must be 1")
    projects = data.get("projects")
    if not isinstance(projects, list) or not projects:
        raise GovernanceError("registry projects must be a non-empty array")
    ids: set[str] = set()
    for project in projects:
        if not isinstance(project, dict):
            raise GovernanceError("registry project must be an object")
        required = {"project_id", "project_path", "root_locator", "roles", "migration_state", "allowed_writers", "owner", "adapter", "root_label"}
        if set(project) - (required | {"inventory_manifest"}) or required - set(project):
            raise GovernanceError("registry project fields are invalid")
        project_id = project["project_id"]
        if not isinstance(project_id, str) or not project_id or project_id in ids:
            raise GovernanceError("project_id must be unique")
        ids.add(project_id)
        _strict_relative(project["project_path"], "project_path")
        locator = project["root_locator"]
        if not isinstance(locator, dict) or locator.get("type") not in LOCATOR_TYPES:
            raise GovernanceError(f"invalid root_locator for {project_id}")
        locator_type = locator["type"]
        if locator_type in {"worktree_branch", "project_relative"}:
            _strict_relative(locator.get("root_relative", ""), "root_relative")
        if locator_type == "worktree_branch" and not isinstance(locator.get("branch"), str):
            raise GovernanceError(f"worktree_branch locator needs branch for {project_id}")
        if locator_type == "environment" and (not isinstance(locator.get("environment"), str) or not locator["environment"]):
            raise GovernanceError(f"environment locator needs environment for {project_id}")
        roles = project["roles"]
        if not isinstance(roles, dict) or not roles or any(mode not in {"ro", "rw"} for mode in roles.values()):
            raise GovernanceError(f"invalid roles for {project_id}")
        if project["migration_state"] not in STATES:
            raise GovernanceError(f"invalid migration state for {project_id}")
        if not isinstance(project["allowed_writers"], list) or not all(isinstance(item, str) and item for item in project["allowed_writers"]):
            raise GovernanceError(f"invalid allowed writers for {project_id}")
        if not all(isinstance(project[key], str) and project[key] for key in {"owner", "adapter", "root_label"}):
            raise GovernanceError(f"invalid descriptive fields for {project_id}")


def get_project(project_id: str, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    registry = registry or load_registry()
    for project in registry["projects"]:
        if project["project_id"] == project_id:
            return project
    raise GovernanceError(f"unknown project: {project_id}")


def _git_text(repo: Path, args: list[str]) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)
    if result.returncode:
        raise GovernanceError(result.stderr.strip() or "Git command failed")
    return result.stdout.strip()


def _worktree_for_branch(control_root: Path, branch: str) -> Path:
    records: list[dict[str, str]] = []
    record: dict[str, str] = {}
    for line in [*_git_text(control_root, ["worktree", "list", "--porcelain"]).splitlines(), ""]:
        if not line:
            if record:
                records.append(record)
                record = {}
            continue
        key, _, value = line.partition(" ")
        record[key] = value
    matches = [item for item in records if item.get("branch") == f"refs/heads/{branch}" and "prunable" not in item]
    if len(matches) != 1:
        raise GovernanceError(f"expected exactly one active worktree for {branch!r}, found {len(matches)}")
    root = Path(matches[0]["worktree"])
    if not root.is_dir():
        raise GovernanceError("registered worktree is unavailable")
    return root


def resolve_project(project_id: str, control_root: Path | None = None, registry_file: Path | None = None) -> dict[str, Any]:
    registry = load_registry(registry_file)
    project = get_project(project_id, registry)
    locator = project["root_locator"]
    control_root = (control_root or repository_root()).resolve()
    locator_type = locator["type"]
    worktree: Path | None = None
    if locator_type == "worktree_branch":
        worktree = _worktree_for_branch(control_root, locator["branch"])
        root = worktree / _strict_relative(locator["root_relative"], "root_relative")
    elif locator_type == "environment":
        configured = os.environ.get(locator["environment"], "").strip()
        if not configured:
            raise GovernanceError(f"environment root is unset: {locator['environment']}")
        root = Path(configured)
    elif locator_type == "project_relative":
        root = control_root / _strict_relative(project["project_path"], "project_path") / _strict_relative(locator["root_relative"], "root_relative")
    elif locator_type == "sidecar":
        sidecar_root = control_root
        if locator.get("branch"):
            sidecar_root = _worktree_for_branch(control_root, locator["branch"])
        sidecar_path = sidecar_root / _strict_relative(locator["sidecar_relative"], "sidecar_relative")
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8-sig"))
            configured = str(sidecar.get(locator.get("json_key", "workspace_root"), "")).strip()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GovernanceError(f"sidecar is unreadable: {sidecar_path}") from exc
        if not configured:
            raise GovernanceError(f"sidecar root is missing: {sidecar_path}")
        root = Path(configured)

    else:
        raise GovernanceError("unsupported root locator")
    root = root.resolve(strict=False)
    return {"registry_schema_version": registry["schema_version"], "project": project, "root": root, "worktree": worktree}


def preflight(project_id: str, mode: str, control_root: Path | None = None, registry_file: Path | None = None) -> dict[str, Any]:
    if mode not in {"read", "write"}:
        raise GovernanceError("mode must be read or write")
    registry = load_registry(registry_file)
    declared_project = get_project(project_id, registry)
    if mode == "write":
        if declared_project["migration_state"] not in WRITABLE_STATES:
            raise GovernanceError(f"project is not writable in state: {declared_project['migration_state']}")
    resolved = resolve_project(project_id, control_root, registry_file)
    project = resolved["project"]
    root: Path = resolved["root"]
    try:
        root_stat = os.stat(_extended(root))
    except OSError as exc:
        raise GovernanceError("canonical root is unavailable") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise GovernanceError("canonical root is unavailable")
    return {
        "ok": True,
        "project_id": project_id,
        "mode": mode,
        "migration_state": project["migration_state"],
        "root": str(root),
        "root_label": project["root_label"],
        "roles": project["roles"],
        "worktree_root": str(resolved["worktree"]) if resolved["worktree"] else None,
        "registry_schema_version": resolved["registry_schema_version"],
        "inventory_manifest": project.get("inventory_manifest"),
    }


def _sha256(path: str | os.PathLike[str], label: str | None = None) -> str:
    digest = hashlib.sha256()
    try:
        with open(_extended(path), "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise GovernanceError(f"cannot hash {label or os.fspath(path)}: {exc}") from exc
    return digest.hexdigest()


HASH_MAX_BYTES = 32 * 1024 * 1024


def _load_inventory_manifest(root: Path | str, manifest_name: str | None) -> list[str]:
    if not manifest_name:
        return []
    root_text = _absolute(root)
    manifest_path = _absolute(os.path.join(root_text, manifest_name))
    _reject_reparse(root_text, manifest_path)
    try:
        manifest_stat = os.stat(_extended(manifest_path))
    except FileNotFoundError as exc:
        raise GovernanceError(f"inventory manifest missing: {manifest_name}") from exc
    except OSError as exc:
        raise GovernanceError(f"inventory manifest unreadable: {manifest_name}: {exc}") from exc
    if not stat.S_ISREG(manifest_stat.st_mode):
        raise GovernanceError(f"inventory manifest missing: {manifest_name}")
    try:
        with open(_extended(manifest_path), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GovernanceError(f"inventory manifest is unreadable: {manifest_name}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("exclude", []), list):
        raise GovernanceError(f"invalid inventory manifest: {manifest_name}")
    return [str(pattern) for pattern in data["exclude"]]


def _matches_excludes(relative: str, excludes: list[str]) -> bool:
    return any(fnmatch.fnmatch(relative, pattern) for pattern in excludes)


def inventory(project_id: str, output: Path, control_root: Path | None = None, registry_file: Path | None = None) -> dict[str, Any]:
    result = preflight(project_id, "read", control_root=control_root, registry_file=registry_file)
    root_text = _absolute(result["root"])
    output_text = _absolute(output)
    output_relative = _relative_to_root(root_text, output_text)
    _reject_reparse(root_text, output_text)
    if not output_relative:
        raise GovernanceError("inventory output must be a file below canonical root")
    excludes = _load_inventory_manifest(root_text, result.get("inventory_manifest"))
    temporary_text = output_text + ".tmp"
    output_key = os.path.normcase(output_relative.replace(os.sep, "/"))
    temporary_key = os.path.normcase(_relative_to_root(root_text, temporary_text).replace(os.sep, "/"))
    files: list[dict[str, Any]] = []
    for relative, path_text, stat_result in _walk_files(root_text):
        if os.path.normcase(relative) in {output_key, temporary_key}:
            continue
        if _matches_excludes(relative, excludes):
            continue
        entry: dict[str, Any] = {
            "path": relative,
            "top_dir": relative.split("/", 1)[0],
            "bytes": stat_result.st_size,
            "mtime_ns": stat_result.st_mtime_ns,
            "sha256": _sha256(path_text, relative) if stat_result.st_size <= HASH_MAX_BYTES else None,
        }
        files.append(entry)
    files.sort(key=lambda item: item["path"])
    top_dirs: dict[str, dict[str, int]] = {}
    for entry in files:
        bucket = top_dirs.setdefault(entry["top_dir"], {"files": 0, "bytes": 0})
        bucket["files"] += 1
        bucket["bytes"] += entry["bytes"]
    declared_roles = set(result["roles"])
    found_dirs = set(top_dirs)
    document = {
        "schema_version": 1,
        "project_id": project_id,
        "root_label": result["root_label"],
        "files": files,
        "summary": {
            "file_count": len(files),
            "top_dirs": top_dirs,
            "declared_roles_missing": sorted(declared_roles - found_dirs),
            "unregistered_top_dirs": sorted(found_dirs - declared_roles),
            "hash_max_bytes": HASH_MAX_BYTES,
            "excluded_patterns": excludes,
        },
    }
    parent = os.path.dirname(output_text)
    if parent:
        try:
            os.makedirs(_extended(parent), exist_ok=True)
        except OSError as exc:
            raise GovernanceError(f"cannot create inventory directory {parent}: {exc}") from exc
    try:
        with open(_extended(temporary_text), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        os.replace(_extended(temporary_text), _extended(output_text))
    except OSError as exc:
        raise GovernanceError(f"cannot write inventory {output_text}: {exc}") from exc
    return {"ok": True, "output": str(output_text), "file_count": len(files), "summary": document["summary"]}


def path_budget(project_id: str, budget: int = DEFAULT_PATH_BUDGET, max_path: int = DEFAULT_MAX_PATH, limit: int = 50, control_root: Path | None = None, registry_file: Path | None = None) -> dict[str, Any]:
    if budget <= 0 or max_path <= 0:
        raise GovernanceError("budget and max_path must be positive")
    if limit < 0:
        raise GovernanceError("limit must be zero or greater")
    result = preflight(project_id, "read", control_root=control_root, registry_file=registry_file)
    root_text = _absolute(result["root"])
    excludes = _load_inventory_manifest(root_text, result.get("inventory_manifest"))
    root_length = len(root_text)
    file_count = 0
    max_absolute_length = root_length
    max_path_entry: dict[str, Any] | None = None
    over_budget_count = 0
    over_max_path_count = 0
    over_budget: list[dict[str, Any]] = []
    oversized: list[dict[str, Any]] = []
    seen_segments: set[str] = set()
    for relative, _path_text, _stat_result in _walk_files(root_text):
        if _matches_excludes(relative, excludes):
            continue
        file_count += 1
        absolute_length = _absolute_length(root_text, relative)
        if absolute_length > max_absolute_length:
            max_absolute_length = absolute_length
            max_path_entry = {"path": relative, "absolute_length": absolute_length}
        if absolute_length > max_path:
            over_max_path_count += 1
        if absolute_length > budget:
            over_budget_count += 1
            over_budget.append({"path": relative, "absolute_length": absolute_length})
        parts = relative.split("/")
        for index, part in enumerate(parts[:-1]):
            if len(part) <= MAX_DIRECTORY_SEGMENT:
                continue
            directory = "/".join(parts[: index + 1])
            if directory in seen_segments:
                continue
            seen_segments.add(directory)
            oversized.append(
                {
                    "path": directory,
                    "segment": part,
                    "segment_length": len(part),
                    "absolute_length": _absolute_length(root_text, directory),
                }
            )
    over_budget.sort(key=lambda item: (-item["absolute_length"], item["path"]))
    oversized.sort(key=lambda item: (-item["segment_length"], item["path"]))
    return {
        "ok": True,
        "project_id": project_id,
        "root": root_text,
        "root_length": root_length,
        "budget": budget,
        "max_path": max_path,
        "file_count": file_count,
        "max_absolute_length": max_absolute_length,
        "max_path_entry": max_path_entry,
        "over_budget_count": over_budget_count,
        "over_max_path_count": over_max_path_count,
        "over_budget": {"count": over_budget_count, "samples": over_budget[:limit], "truncated": over_budget_count > limit},
        "oversized_segments": {
            "segment_threshold": MAX_DIRECTORY_SEGMENT,
            "count": len(oversized),
            "samples": oversized[:limit],
            "truncated": len(oversized) > limit,
        },
        "excluded_patterns": excludes,
    }


def compare(source: Path, target: Path) -> dict[str, Any]:
    def index(path: Path) -> dict[str, dict[str, Any]]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            raise GovernanceError(f"invalid inventory: {path}")
        return {item["path"]: item for item in data["files"]}
    source_files, target_files = index(source), index(target)
    results: list[dict[str, str]] = []
    for path in sorted(set(source_files) | set(target_files)):
        left, right = source_files.get(path), target_files.get(path)
        if left is None:
            category = "target-only"
        elif right is None:
            category = "source-only"
        elif left.get("sha256") and right.get("sha256"):
            category = "identical" if left["sha256"] == right["sha256"] else "conflict"
        elif left.get("bytes") != right.get("bytes"):
            category = "conflict"
        else:
            category = "large-unverified"
        results.append({"path": path, "classification": category})
    return {"ok": True, "entries": results}


def _emit(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", metavar="PATH", help="registry file to read instead of the shared local_asset_roots.json")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("validate-registry")
    resolve_parser = subcommands.add_parser("resolve"); resolve_parser.add_argument("--project", required=True)
    preflight_parser = subcommands.add_parser("preflight"); preflight_parser.add_argument("--project", required=True); preflight_parser.add_argument("--mode", required=True, choices=("read", "write"))
    inventory_parser = subcommands.add_parser("inventory"); inventory_parser.add_argument("--project", required=True); inventory_parser.add_argument("--output", required=True)
    budget_parser = subcommands.add_parser("path-budget"); budget_parser.add_argument("--project", required=True); budget_parser.add_argument("--budget", type=int, default=DEFAULT_PATH_BUDGET); budget_parser.add_argument("--max-path", type=int, default=DEFAULT_MAX_PATH); budget_parser.add_argument("--limit", type=int, default=50)
    compare_parser = subcommands.add_parser("compare"); compare_parser.add_argument("--source-inventory", required=True); compare_parser.add_argument("--target-inventory", required=True)
    args = parser.parse_args()
    registry_file = Path(args.registry) if args.registry else None
    try:
        if args.command == "validate-registry":
            registry = load_registry(registry_file); _emit({"ok": True, "schema_version": registry["schema_version"], "project_count": len(registry["projects"])})
        elif args.command == "resolve":
            resolved = resolve_project(args.project, registry_file=registry_file); _emit({"ok": True, "project_id": args.project, "root": str(resolved["root"]), "root_label": resolved["project"]["root_label"], "worktree_root": str(resolved["worktree"]) if resolved["worktree"] else None})
        elif args.command == "preflight":
            _emit(preflight(args.project, args.mode, registry_file=registry_file))
        elif args.command == "inventory":
            _emit(inventory(args.project, Path(args.output), registry_file=registry_file))
        elif args.command == "path-budget":
            _emit(path_budget(args.project, args.budget, args.max_path, args.limit, registry_file=registry_file))
        else:
            _emit(compare(Path(args.source_inventory), Path(args.target_inventory)))
        return 0
    except (GovernanceError, OSError, json.JSONDecodeError) as exc:
        _emit({"ok": False, "error": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
