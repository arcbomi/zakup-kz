"""Workspace discovery, numbered state directories, and folder-only lot tracking."""

from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from zakup_core.errors import (
    CliUsageError,
    InvalidStateTransitionError,
    NotFoundError,
    WorkspaceConfigError,
)

ALMATY = ZoneInfo("Asia/Almaty")

STATES = ("1_selecting", "1_giveup", "2_submitted", "3_won", "3_lost")
LEGACY_STATE_MAP = {
    "1_selecting": ("selecting", "review"),
    "1_giveup": ("giveup",),
    "2_submitted": ("submitted",),
    "3_won": ("won",),
    "3_lost": ("lost", "unwin"),
}
STATE_ALIASES = {
    "selecting": "1_selecting",
    "review": "1_selecting",
    "giveup": "1_giveup",
    "submitted": "2_submitted",
    "won": "3_won",
    "lost": "3_lost",
    "unwin": "3_lost",
}
STATE_CHOICES = (*STATES, *STATE_ALIASES)

TRANSITIONS = {
    "1_selecting": {"2_submitted", "1_giveup"},
    "1_giveup": {"1_selecting"},
    "2_submitted": {"3_won", "3_lost"},
}

WORKSPACE_MARKERS = (
    "1_selecting",
    "1_giveup",
    "2_submitted",
    "3_won",
    "3_lost",
    "keywords",
    "selecting",
    "lost",
    "giveup",
    "review",
)

PLATFORM_ALIASES = {
    "gov": "goszakup",
    "goszakup": "goszakup",
    "zakup": "goszakup",
    "samruk": "samruk",
    "samruk-kazyna": "samruk",
    "sk": "samruk",
    "eurasiantech": "eurasiantech",
    "eurasiantech-tender": "eurasiantech",
    "et": "eurasiantech",
}

IDENTIFIER_RE = re.compile(r"[0-9](?:[^\W_]|[.-])*")
ANNOUNCEMENT_PREFIX_RE = re.compile(r"^([0-9]+-[0-9]+)")
LOT_NUMBER_RE = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])[0-9]+-[A-ZА-ЯЁ]+[0-9]+(?![0-9A-Za-zА-Яа-яЁё])")


def normalize_state(state):
    """Map canonical or legacy state name to numbered state directory name."""
    if state is None:
        return None
    key = str(state).strip().lower()
    if key in STATES:
        return key
    if key in STATE_ALIASES:
        return STATE_ALIASES[key]
    raise CliUsageError(
        f"Unknown workspace state: {state!r}. Expected one of {', '.join(STATES)} "
        f"(or aliases: {', '.join(STATE_ALIASES)})."
    )


def normalize_platform(value):
    """Normalize platform alias to canonical name: goszakup, samruk, or eurasiantech."""
    key = str(value).strip().lower()
    if key not in PLATFORM_ALIASES:
        raise CliUsageError(
            f"Unknown platform: {value!r}. Expected 'goszakup' (gov), 'samruk' (sk), or 'eurasiantech' (et)."
        )
    return PLATFORM_ALIASES[key]


def detect_platform(workspace, *, default="goszakup"):
    """Auto-detect platform from workspace path components."""
    if workspace is None:
        return default
    path = Path(workspace).resolve()
    candidates = [path.name.lower()]
    if path.parent != path:
        candidates.append(path.parent.name.lower())
    for name in candidates:
        if name in ("samruk-kazyna", "samruk", "sk"):
            return "samruk"
        if name in ("eurasiantech", "eurasiantech-tender", "et"):
            return "eurasiantech"
        if name in ("goszakup", "gov"):
            return "goszakup"
    return default


def discover_workspace(start=None):
    """Walk up from start (or cwd) to locate a procurement workspace directory."""
    current = Path(start).expanduser().resolve() if start is not None else Path.cwd().resolve()
    for directory in (current, *current.parents):
        if any((directory / marker).is_dir() for marker in WORKSPACE_MARKERS):
            return directory
    default = Path.home() / "zakup"
    return default if default.is_dir() else None


def resolve_workspace(workspace, *, required=False):
    """Resolve explicit workspace path or auto-discover from cwd."""
    if workspace is not None:
        root = Path(workspace).expanduser().resolve()
        if not root.is_dir():
            raise WorkspaceConfigError(
                f"Procurement workspace does not exist: {root}",
                hint="Pass an existing directory to --workspace DIR.",
            )
        return root
    found = discover_workspace()
    if found is None and required:
        raise WorkspaceConfigError(
            "No procurement workspace found.",
            hint="Run inside a workspace containing 1_selecting/ or pass --workspace DIR.",
        )
    return found


def state_dirs_for_read(root, canonical_state):
    """Return existing directories for a canonical state (numbered first, then legacy)."""
    canonical = normalize_state(canonical_state)
    root = Path(root)
    dirs = []
    primary = root / canonical
    if primary.is_dir():
        dirs.append(primary)
    for legacy in LEGACY_STATE_MAP.get(canonical, ()):
        candidate = root / legacy
        if candidate.is_dir() and candidate not in dirs:
            dirs.append(candidate)
    return dirs


def find_selecting_rules(root):
    """Find selecting.md inside 1_selecting/ (preferred) or workspace root (fallback)."""
    root = Path(root)
    candidates = (
        root / "1_selecting" / "selecting.md",
        root / "selecting.md",
        root / "1_selecting" / "selecting rule.md",
        root / "selecting rule.md",
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def find_keywords_dir(workspace=None):
    """Locate root keywords/ directory relative to a platform workspace or root."""
    if workspace is not None:
        root = Path(workspace).expanduser().resolve()
        for candidate in (root / "keywords", root.parent / "keywords"):
            if candidate.is_dir():
                return candidate
    discovered = discover_workspace()
    if discovered is not None:
        for candidate in (discovered / "keywords", discovered.parent / "keywords"):
            if candidate.is_dir():
                return candidate
    return None


@contextmanager
def workspace_lock(root):
    lock_path = Path(root) / ".tenders.lock"
    with lock_path.open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def record_id(lot):
    parts = [str(lot.get(field) or "").strip().upper() for field in ("announcement", "lot")]
    if not all(IDENTIFIER_RE.fullmatch(part) for part in parts):
        raise WorkspaceConfigError("Each candidate must have a valid announcement and lot ID")
    return "_".join(parts)


def existing_record(root, identifier):
    """Find an existing lot folder across numbered and legacy state directories."""
    root = Path(root)
    for state in STATES:
        for state_dir in state_dirs_for_read(root, state):
            candidate = state_dir / identifier
            if candidate.is_dir():
                return candidate, state
    return None, None


def unique_dest(parent_dir, name):
    """Return a non-colliding subdirectory path inside parent_dir."""
    dest = Path(parent_dir) / name
    if not dest.exists():
        return dest
    suffix = 2
    while True:
        candidate = Path(parent_dir) / f"{name}_{suffix}"
        if not candidate.exists():
            return candidate
        suffix += 1


def write_giveup_note(lot_dir, *, title, reason, now=None, details_lines=None):
    """Write or append giveup.md INSIDE the lot folder (never loose in 1_giveup/)."""
    lot_dir = Path(lot_dir)
    now_dt = now or datetime.now(ALMATY)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=ALMATY)
    else:
        now_dt = now_dt.astimezone(ALMATY)
    note_path = lot_dir / "giveup.md"
    lines = [
        f"# {title}",
        "",
        f"- Decision — moved to `1_giveup/` on {now_dt.strftime('%Y-%m-%d')} (Almaty time): {reason}.",
    ]
    if details_lines:
        lines.extend(details_lines)
    content = "\n".join(lines).rstrip() + "\n"
    if note_path.exists():
        existing = note_path.read_text(encoding="utf-8")
        separator = "\n---\n\n" if existing.strip() else ""
        note_path.write_text(existing + separator + content, encoding="utf-8")
    else:
        note_path.write_text(content, encoding="utf-8")
    return note_path


def save_candidates(root, lots, *, summary=True, print_paths=True):
    """Save candidate lot dicts into folder-only records under 1_selecting/."""
    root = Path(root)
    if not isinstance(lots, list) or not all(isinstance(lot, dict) for lot in lots):
        raise WorkspaceConfigError("Expected a JSON array of candidate objects")
    candidates = [(record_id(lot), lot) for lot in lots]
    saved = []
    with workspace_lock(root):
        target_state_dir = root / "1_selecting"
        target_state_dir.mkdir(parents=True, exist_ok=True)
        for identifier, lot in candidates:
            existing, _ = existing_record(root, identifier)
            if existing is not None:
                continue
            target = target_state_dir / identifier
            with TemporaryDirectory(prefix=".candidate-", dir=root) as directory:
                staged = Path(directory) / identifier
                staged.mkdir()
                (staged / "docs").mkdir()
                (staged / "lot.json").write_text(
                    json.dumps(lot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                staged.rename(target)
            saved.append(target.relative_to(root))
    if print_paths:
        for path in saved:
            print(path, flush=True)
    if summary:
        print(f"New candidates: {len(saved)}. Results received: {len(lots)}.", flush=True)
    return saved


def list_records(root, state=None):
    """Return sorted relative paths of tracked lot folders (folder-only)."""
    root = Path(root)
    states = (normalize_state(state),) if state else STATES
    found = []
    seen = set()
    for canonical in states:
        for directory in state_dirs_for_read(root, canonical):
            for entry in sorted(directory.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(".") or not entry.is_dir():
                    continue
                rel = entry.relative_to(root)
                if rel not in seen:
                    seen.add(rel)
                    found.append(rel)
    return found


def tracked_lots(workspace, include_selecting):
    """Collect lot numbers and announcement prefixes already tracked in the workspace."""
    lots, announcements = set(), set()
    if not workspace or not Path(workspace).is_dir():
        return lots, announcements
    workspace = Path(workspace)

    # Scan 1_giveup (and legacy giveup/)
    for giveup_dir in state_dirs_for_read(workspace, "1_giveup"):
        for record in giveup_dir.glob("*.md"):
            if not record.is_file():
                continue
            numbers = LOT_NUMBER_RE.findall(record.read_text(encoding="utf-8", errors="ignore").upper())
            lots.update(numbers)
            if not numbers and re.fullmatch(r"[0-9]+-[0-9]+", record.stem):
                announcements.add(record.stem)
        for entry in giveup_dir.glob("*/"):
            if not entry.is_dir():
                continue
            match = ANNOUNCEMENT_PREFIX_RE.match(entry.name)
            if match:
                announcements.add(match.group(1))
            lots.update(LOT_NUMBER_RE.findall(entry.name.upper()))
            giveup_note = entry / "giveup.md"
            if giveup_note.is_file():
                lots.update(LOT_NUMBER_RE.findall(giveup_note.read_text(encoding="utf-8", errors="ignore").upper()))

    directories = []
    for state in ("3_lost", "2_submitted", "3_won"):
        directories.extend(state_dirs_for_read(workspace, state))
    if include_selecting:
        directories.extend(state_dirs_for_read(workspace, "1_selecting"))
        directories.append(workspace)

    for directory in directories:
        for entry in directory.glob("*/"):
            if not entry.is_dir():
                continue
            match = ANNOUNCEMENT_PREFIX_RE.match(entry.name)
            if match:
                announcements.add(match.group(1))
            lots.update(LOT_NUMBER_RE.findall(entry.name.upper()))
    return lots, announcements


def move_record(
    root,
    announcement,
    lot,
    target_state,
    *,
    evidence,
    no_specialists=False,
    no_material_resources=False,
    now=None,
):
    """Move a tracked lot folder between valid numbered workspace states."""
    root = Path(root)
    identifier = record_id({"announcement": announcement, "lot": lot})
    canonical_target = normalize_state(target_state)
    evidence_text = (evidence or "").strip()
    if not evidence_text:
        raise CliUsageError("--evidence must identify the supporting document, protocol, or decision")

    now_dt = now or datetime.now(ALMATY)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=ALMATY)
    else:
        now_dt = now_dt.astimezone(ALMATY)

    with workspace_lock(root):
        record, source_state = existing_record(root, identifier)
        if record is None:
            raise NotFoundError(
                f"No tracked record for {identifier}",
                hint="Check tracked folders with `list` before moving.",
            )
        allowed = TRANSITIONS.get(source_state, set())
        if canonical_target not in allowed:
            allowed_str = ", ".join(sorted(allowed)) or "none (terminal state)"
            raise InvalidStateTransitionError(
                f"Cannot move {identifier} from {source_state} to {canonical_target}",
                hint=f"Allowed targets from {source_state}: {allowed_str}.",
                details={"from": source_state, "to": canonical_target, "allowed": sorted(allowed)},
            )
        if no_specialists and no_material_resources:
            evidence_text += " | Confirmed: no specialists or material resources requirement."
        elif no_specialists:
            evidence_text += " | Confirmed: no specialists requirement."
        elif no_material_resources:
            evidence_text += " | Confirmed: no material resources requirement."

        entry = {
            "at": now_dt.isoformat(),
            "from": source_state,
            "to": canonical_target,
            "evidence": evidence_text,
        }
        with (record / "history.jsonl").open("a", encoding="utf-8") as history:
            history.write(json.dumps(entry, ensure_ascii=False) + "\n")

        target_dir = root / canonical_target
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_dest(target_dir, record.name)
        shutil.move(str(record), str(dest))

        if canonical_target == "1_giveup":
            write_giveup_note(
                dest,
                title=f"{announcement} · {lot}",
                reason=evidence_text,
                now=now_dt,
            )

    return dest.relative_to(root)
