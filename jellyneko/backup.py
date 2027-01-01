"""Local, inspectable backups, the cache cleanup and the full reset."""

import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path

from .credentials import _unprotect

PREFERENCES_FILE = "preferences.json"
SETTINGS_FILES = ("config.toml", "credentials.dat", PREFERENCES_FILE)
FORMAT = 1
PENDING_FILE = ".pending-data-reset.json"
LOG_NAMES = ("jellyneko.log", "not_found.log")
# German file names used by earlier versions -> current name. Older backups still contain them.
LEGACY_NAMES = {
    "einstellungen.json": PREFERENCES_FILE,
    "nicht_gefunden.log": "not_found.log",
    "nicht_gefunden.log.1": "not_found.log.1",
    "cache/zuordnung.json": "cache/matching.json",
}
DEFAULT_KEEP_BACKUPS = 10


def migrate_file_names(app_dir: Path) -> None:
    """Rename files of earlier versions. Runs before anything opens them; an existing new file wins."""
    for old, new in LEGACY_NAMES.items():
        source, target = app_dir / old, app_dir / new
        if source.is_file() and not target.exists():
            try:
                source.rename(target)
            except OSError:
                pass   # still in use: try again on the next start


def backup_root(app_dir: Path) -> Path:
    return app_dir / "backups"


def list_backups(app_dir: Path) -> list[Path]:
    root = backup_root(app_dir)
    if not root.is_dir():
        return []
    def order(path: Path) -> tuple[float, int]:
        match = re.fullmatch(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_[+-]\d{4})(?:_(\d+))?", path.name)
        suffix = int(match.group(2) or 1) if match else 1
        try:
            created = json.loads((path / "manifest.json").read_text(encoding="utf-8"))["created_at"]
            return datetime.fromisoformat(created).timestamp(), suffix
        except (OSError, ValueError, KeyError, TypeError):
            return path.stat().st_mtime, suffix

    return sorted((p for p in root.iterdir() if p.is_dir() and not p.is_symlink()
                   and not p.name.startswith(".") and (p / "manifest.json").is_file()),
                  key=order, reverse=True)


def backup_limit(app_dir: Path) -> int:
    """Read the user's retention preference; damaged preferences use the safe default."""
    try:
        value = json.loads((app_dir / PREFERENCES_FILE).read_text(encoding="utf-8"))["keep_backups"]
        return value if type(value) is int and 1 <= value <= 100 else DEFAULT_KEEP_BACKUPS
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_KEEP_BACKUPS


def prune_backups(app_dir: Path, keep: int, protect: set[str] | None = None) -> int:
    """Delete only older, validated backup folders in this installation."""
    if type(keep) is not int or not 1 <= keep <= 100:
        raise ValueError("Keep backups must be between 1 and 100")
    root = backup_root(app_dir)
    if root.is_symlink() or root.resolve().parent != app_dir.resolve():
        raise ValueError("Invalid backup folder")
    protected = set(protect or ())
    marker = app_dir / PENDING_FILE
    if marker.is_file():
        try:
            operation = json.loads(marker.read_text(encoding="utf-8"))
            if operation.get("action") == "restore":
                protected.add(operation.get("backup", ""))
        except (OSError, ValueError, TypeError):
            pass
    removed = 0
    for path in list_backups(app_dir)[keep:]:
        if path.name in protected:
            continue
        if path.resolve().parent != root.resolve():
            raise ValueError("Invalid backup location")
        shutil.rmtree(path)
        removed += 1
    return removed


def _extra_files(app_dir: Path) -> list[Path]:
    cache = app_dir / "cache"
    paths = [p for p in cache.rglob("*") if p.is_file() and not p.is_symlink()] if cache.is_dir() else []
    for name in LOG_NAMES:
        paths.extend(p for pattern in (name, name + ".*") for p in app_dir.glob(pattern)
                     if p.is_file() and not p.is_symlink())
    return sorted(paths)


def create_backup(app_dir: Path, include_cache_logs: bool = False,
                  protect: set[str] | None = None) -> Path:
    """Store the current settings in a local-time folder, including its UTC offset."""
    root = backup_root(app_dir)
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone()
    name = stamp.strftime("%Y-%m-%d_%H-%M-%S_%z")
    target = root / name
    index = 2
    while target.exists():
        target = root / f"{name}_{index}"
        index += 1
    staging = Path(tempfile.mkdtemp(prefix=".creating-", dir=root))
    try:
        files = {}
        for filename in SETTINGS_FILES:
            source = app_dir / filename
            if source.is_file():
                content = source.read_bytes()
                (staging / filename).write_bytes(content)
                files[filename] = hashlib.sha256(content).hexdigest()
        extras = {}
        if include_cache_logs:
            for source in _extra_files(app_dir):
                relative = source.relative_to(app_dir)
                content = source.read_bytes()
                (staging / relative).parent.mkdir(parents=True, exist_ok=True)
                (staging / relative).write_bytes(content)
                extras[relative.as_posix()] = hashlib.sha256(content).hexdigest()
        manifest = {"format": FORMAT, "created_at": stamp.isoformat(timespec="microseconds"), "files": files,
                    "includes_cache_logs": include_cache_logs, "extras": extras}
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        staging.rename(target)
        try:
            prune_backups(app_dir, backup_limit(app_dir), protect=protect)
        except (OSError, ValueError) as exc:
            # A successful backup must not be reported as failed because cleanup failed.
            import logging
            logging.getLogger(__name__).warning("Could not remove older backups: %s", exc)
        return target
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _contents(backup: Path) -> tuple[dict[str, bytes | None], dict[str, bytes], bool]:
    try:
        manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
        stored = manifest["files"]
        files = {LEGACY_NAMES.get(name, name): (name, digest) for name, digest in stored.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid backup manifest") from exc
    if manifest.get("format") != FORMAT or not set(files) <= set(SETTINGS_FILES):
        raise ValueError("Unsupported or invalid backup")
    if "config.toml" not in files:
        raise ValueError("Backup has no config.toml")
    contents: dict[str, bytes | None] = {}
    for filename in SETTINGS_FILES:
        if filename not in files:
            contents[filename] = None
            continue
        stored_name, digest = files[filename]
        data = (backup / stored_name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Backup file is damaged: {filename}")
        contents[filename] = data
    tomllib.loads(contents["config.toml"].decode("utf-8"))
    if contents[PREFERENCES_FILE] is not None:
        if not isinstance(json.loads(contents[PREFERENCES_FILE].decode("utf-8")), dict):
            raise ValueError("Invalid preferences in backup")
    if contents["credentials.dat"] is not None:
        try:
            _unprotect(contents["credentials.dat"])
        except (OSError, ValueError) as exc:
            raise ValueError("Encrypted credentials cannot be read by this Windows account") from exc
    extras = {}
    names = manifest.get("extras", {})
    if not isinstance(names, dict):
        raise ValueError("Invalid backup contents")
    for name, digest in names.items():
        if not isinstance(name, str):
            raise ValueError("Invalid backup path")
        parts, current = Path(name).parts, LEGACY_NAMES.get(name, name)
        if not parts or ".." in parts or Path(name).is_absolute() or (
                parts[0] != "cache" and not any(current == log or current.startswith(log + ".") for log in LOG_NAMES)):
            raise ValueError("Invalid backup path")
        data = (backup / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Backup file is damaged: {name}")
        extras[current] = data
    return contents, extras, bool(manifest.get("includes_cache_logs", False))


def _replace_settings(app_dir: Path, contents: dict[str, bytes | None]) -> None:
    """Replace each file; restore the originals if a write fails halfway through."""
    original = {name: (app_dir / name).read_bytes() if (app_dir / name).is_file() else None
                for name in SETTINGS_FILES}

    def put(name: str, data: bytes | None) -> None:
        path = app_dir / name
        if data is None:
            path.unlink(missing_ok=True)
        else:
            fd, temp = tempfile.mkstemp(prefix=f".{name}-", dir=app_dir)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(data)
                os.replace(temp, path)
            finally:
                Path(temp).unlink(missing_ok=True)

    changed = []
    try:
        for name in SETTINGS_FILES:
            put(name, contents[name])
            changed.append(name)
    except OSError:
        for name in reversed(changed):
            put(name, original[name])
        raise


def restore_backup(app_dir: Path, backup: Path) -> tuple[Path, bool]:
    """Validate before changing anything and save the current state for undo."""
    root = backup_root(app_dir).resolve()
    if backup.resolve().parent != root or not backup.is_dir():
        raise ValueError("Choose a backup from this JellyNeko installation")
    contents, _extras, has_extras = _contents(backup)
    safety_backup = create_backup(app_dir, include_cache_logs=has_extras, protect={backup.name})
    _replace_settings(app_dir, contents)
    if has_extras:
        _schedule(app_dir, {"action": "restore", "backup": backup.name})
    return safety_backup, has_extras


def schedule_full_reset(app_dir: Path, delete_backups: bool = False, keep: str | None = None) -> None:
    """Return to a fresh download on the next start. `keep` names a backup that always survives."""
    _schedule(app_dir, {"action": "full_reset", "delete_backups": delete_backups, "keep": keep})


def _delete_everything(app_dir: Path, delete_backups: bool, keep: str | None) -> None:
    """Remove every file JellyNeko creates; the program itself and foreign files are not touched."""
    for name in (*SETTINGS_FILES, "config.example.toml", *LEGACY_NAMES):
        (app_dir / name).unlink(missing_ok=True)
    for name in SETTINGS_FILES:   # leftovers of an interrupted save
        (app_dir / name).with_suffix(".tmp").unlink(missing_ok=True)
    root = backup_root(app_dir)
    if delete_backups and root.is_dir():
        if root.is_symlink() or root.resolve().parent != app_dir.resolve():
            raise ValueError("Invalid backup folder")
        for path in list_backups(app_dir):
            if path.name != keep:
                shutil.rmtree(path)
        if not any(root.iterdir()):
            root.rmdir()


def schedule_cache_reset(app_dir: Path) -> None:
    """Clear only the active cache on next launch; preserve logs and backups."""
    if (app_dir / PENDING_FILE).exists():
        raise ValueError("Restart JellyNeko to finish the pending data change first")
    _schedule(app_dir, {"action": "clear_cache"})


def _schedule(app_dir: Path, operation: dict) -> None:
    path = app_dir / PENDING_FILE
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(operation), encoding="utf-8")
    os.replace(temp, path)


def finish_pending_data_change(app_dir: Path) -> str | None:
    """Run before logging starts, so Windows will allow the log files to be replaced."""
    marker = app_dir / PENDING_FILE
    if not marker.is_file():
        return None
    try:
        operation = json.loads(marker.read_text(encoding="utf-8"))
        action = operation.get("action")
        if action not in ("reset", "restore", "clear_cache", "full_reset"):
            raise ValueError("Unknown pending data operation")
        extras = {}
        if action == "restore":
            name = operation.get("backup", "")
            folder = backup_root(app_dir) / name
            if not name or folder.resolve().parent != backup_root(app_dir).resolve():
                raise ValueError("Invalid backup location")
            _settings, extras, has_extras = _contents(folder)
            if not has_extras:
                raise ValueError("Backup has no cache or logs")
        cache = app_dir / "cache"
        if cache.is_dir():
            if cache.is_symlink() or cache.resolve().parent != app_dir.resolve():
                raise ValueError("Invalid cache folder")
            shutil.rmtree(cache)
        if action != "clear_cache":
            for path in _extra_files(app_dir):
                if path.parent == app_dir:
                    path.unlink()
        if action == "full_reset":
            _delete_everything(app_dir, operation.get("delete_backups") is True, operation.get("keep"))
        if action == "restore":
            for name, data in extras.items():
                target = app_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        marker.unlink()
        return None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return str(exc)
