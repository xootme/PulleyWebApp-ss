"""
project_file.py — a CCT project file: one zip carrying a design and its
boards, saved on the customer's PC (0.94.0; the owner's "two storage
options", 2026-12-07, and E-Box's Q5 a: one convention, separate file types
per app; E-Box's STORAGE_OPTIONS_PLAN.md §8). Inert until an app adopts it.

The convention, for every app's file type:
- a zip whose first member is manifest.json,
    {"cct_project": 1, "tool": "<app id>", "format": "<file type>", "version": <int>}
  (extra keys are kept and ignored);
- design.cct.json, the app's own JSON object (if it names a "tool", it must
  be the manifest's);
- boards/<key>.cctboard, each board's .cctboard exactly as cct_pcb's
  board_package packs it, named by the sha256 of its bytes (the key E-Box
  pins boards by), at most BOARD_MAX_BYTES (board_package.MAX_PACKAGE_BYTES);
- any other member a file type declares (Kind.members), by name pattern,
  size cap and count. Nothing else.

The file types (KINDS; an app may register its own):
- EBOX, E-Box Designer's .ebox: a design and up to 20 boards, 64 MB.
- CCTPCB, PCB Importer's .cctpcb: one board (PCBImporter, 2026-12-07: only
  the saved board stays on the PC), design.cct.json up to 64 KB, 16 MB.

    data = project_file.write(EBOX, design, boards)        # bytes, repeatable
    p = project_file.read(data, EBOX)                      # Project, or ProjectFileError
    p.design, p.boards                                     # {key: .cctboard bytes}
    project_file.read_boards(data)                         # any known type's boards only
    project_file.peek(data)                                # the manifest, or None

Reading never trusts the zip: the whole file is capped (Kind.max_bytes);
every member is a plain file (STORED or DEFLATED, not encrypted) with a safe
name (no folders but a type's own, no "..", no absolute or backslash path),
no name twice, each declared member within its count; each is read through
a bounded read that stops one byte past its cap, whatever the zip's header
says (a zip bomb stops there); then each member's own check (a board's
sha256 against its name, the design's JSON). Each app adds its own checks of
what it reads (E-Box: board_package.unpack of each board).

Another type's file is refused by name: "This is a PCB Importer board, not
an E-Box design." (ProjectFileError.code "other"); read_boards opens any
known type's file for its boards only (PCBImporter's request: a board saved
on the PC, put into an enclosure), each still checked against its key and
caps.

TEXTS are the page's words for each refusal: built with my recommendations
(and PCBImporter's for its own), approved by the owner ("approve the 0.94.0
wording", 2026-12-08).
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import re
import zipfile
import zlib
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

CONVENTION = 1
MANIFEST = "manifest.json"
DESIGN = "design.cct.json"
BOARD_PATTERN = r"boards/[0-9a-f]{64}\.cctboard"
BOARD_MAX_BYTES = 5 * 1024 * 1024          # cct_pcb board_package.MAX_PACKAGE_BYTES
MANIFEST_MAX_BYTES = 16 * 1024
MAX_ENTRIES = 256                          # zip entries looked at, before anything else
NAME_MAX = 255
_FIXED_DATE = (1980, 1, 1, 0, 0, 0)        # repeatable bytes, as board_package's
_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

# The page's words, by ProjectFileError.code: the owner's ("approve the
# 0.94.0 wording", 2026-12-08; PCBImporter's draft for "other"). {this}/{other}: a Kind's
# noun ("an E-Box design"); {short}: its short name; {app}: its app;
# {mb}: its cap; {why}: what's wrong, in a few words.
TEXTS = {
    "other": "This is {other}, not {this}.",
    "unknown_tool": "This file was saved by another program, not as {this}.",
    "not_project": "This isn't {this} file.",
    "newer": "This {short} was saved by a newer {app}. Reload the page, then open it again.",
    "too_big": "This file is larger than the {mb} MB {this} can be.",
    "damaged": "This {short} can't be opened: {why}.",
}


class ProjectFileError(ValueError):
    """A file that can't be opened, with the page's words (str) and a code:
    "other", "unknown_tool", "not_project", "newer", "too_big", "damaged"."""

    def __init__(self, message: str, code: str = "damaged", other: Optional["Kind"] = None):
        super().__init__(message)
        self.code = code
        self.other = other              # "other": the file's own type


@dataclass(frozen=True)
class Member:
    """A kind of member a file type holds: names matching `pattern` (whole
    name), each at most `max_bytes`, between `min_count` and `max_count` of
    them; `check(name, data)` raises ValueError with what's wrong."""
    pattern: str
    max_bytes: int
    min_count: int = 0
    max_count: int = 1
    check: Optional[Callable[[str, bytes], None]] = None

    def matches(self, name: str) -> bool:
        return re.fullmatch(self.pattern, name) is not None


@dataclass(frozen=True)
class Kind:
    """One app's file type."""
    tool: str                 # the app's id, as cct_common knows it ("ebox", "pcbimporter")
    format: str               # the file type ("ebox", "cctpcb")
    extension: str            # ".ebox"
    app: str                  # "E-Box Designer"
    noun: str                 # "an E-Box design"
    short: str                # "E-Box design"
    version: int              # the newest version this app reads and writes
    members: tuple            # Member, ...
    max_bytes: int            # the whole file

    def member_for(self, name: str) -> Optional[Member]:
        return next((m for m in self.members if m.matches(name)), None)

    def with_member(self, member: Member, *, max_bytes: Optional[int] = None) -> "Kind":
        """The same type with one more member (a later addition, e.g. PCB
        Importer's answers.json if the owner wants it)."""
        return dataclasses.replace(self, members=self.members + (member,),
                                   max_bytes=self.max_bytes if max_bytes is None else max_bytes)


@dataclass(frozen=True)
class Project:
    kind: Kind
    manifest: dict
    design: dict
    boards: dict              # {key: .cctboard bytes}
    members: dict             # {name: bytes}, every member but the manifest

    @property
    def version(self) -> int:
        return self.manifest["version"]


def _design_check(tool: str):
    def check(name: str, data: bytes) -> None:
        obj = _json(data, name)
        if "tool" in obj and obj["tool"] != tool:
            raise ValueError(f"{name} belongs to another program")
    return check


def _board_check(name: str, data: bytes) -> None:
    key = name[len("boards/"):-len(".cctboard")]
    if hashlib.sha256(data).hexdigest() != key:
        raise ValueError(f"{name} doesn't match its key: the board was changed")


def design_member(tool: str, max_bytes: int) -> Member:
    return Member(re.escape(DESIGN), max_bytes, 1, 1, _design_check(tool))


def boards_member(min_count: int, max_count: int) -> Member:
    return Member(BOARD_PATTERN, BOARD_MAX_BYTES, min_count, max_count, _board_check)


EBOX = Kind("ebox", "ebox", ".ebox", "E-Box Designer", "an E-Box design", "E-Box design", 1,
            (design_member("ebox", 2 * 1024 * 1024), boards_member(0, 20)), 64 * 1024 * 1024)
CCTPCB = Kind("pcbimporter", "cctpcb", ".cctpcb", "PCB Importer", "a PCB Importer board",
              "PCB Importer board", 1, (design_member("pcbimporter", 64 * 1024), boards_member(1, 1)),
              16 * 1024 * 1024)
KINDS: dict = {}


def register(kind: Kind) -> Kind:
    """Make a file type known (refused by name, read_boards); one per (tool, format)."""
    if not (_ID.fullmatch(kind.tool) and _ID.fullmatch(kind.format)):
        raise ValueError("a file type's tool and format are short lower-case ids")
    if any(m.matches(MANIFEST) for m in kind.members):
        raise ValueError("manifest.json is the convention's own")
    KINDS[(kind.tool, kind.format)] = kind
    return kind


register(EBOX)
register(CCTPCB)


def _words(code: str, kind: Kind, *, other: Optional[Kind] = None, why: str = "") -> str:
    return TEXTS[code].format(this=kind.noun, short=kind.short, app=kind.app,
                              other=other.noun if other else "", mb=kind.max_bytes // (1024 * 1024), why=why)


def _damaged(kind: Kind, why: str) -> ProjectFileError:
    return ProjectFileError(_words("damaged", kind, why=why), "damaged")


def _json(data: bytes, name: str) -> dict:
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError(f"{name} isn't readable JSON") from None
    if not isinstance(obj, dict):
        raise ValueError(f"{name} isn't a JSON object")
    return obj


def _unsafe(name: str) -> Optional[str]:
    """Why a member's name is refused, or None."""
    if not name or len(name) > NAME_MAX or "\x00" in name:
        return "a file has no usable name"
    if "\\" in name or ":" in name or name.startswith("/"):
        return f"{name!r} points outside the file"
    parts = name.rstrip("/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return f"{name!r} points outside the file"
    return None


def _open(blob, kind: Kind) -> zipfile.ZipFile:
    if not isinstance(blob, (bytes, bytearray)):
        raise TypeError("a project file is bytes")
    if len(blob) > kind.max_bytes:
        raise ProjectFileError(_words("too_big", kind), "too_big")
    try:
        return zipfile.ZipFile(io.BytesIO(bytes(blob)))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError):
        raise ProjectFileError(_words("not_project", kind), "not_project") from None


def _bounded(z: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int, kind: Kind) -> bytes:
    """The member's bytes, never reading more than cap + 1 whatever its header says."""
    try:
        with z.open(info) as f:
            data = f.read(cap + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, OSError, NotImplementedError, RuntimeError, ValueError):
        raise _damaged(kind, f"{info.filename} is damaged") from None
    if len(data) > cap:
        raise _damaged(kind, f"{info.filename} is larger than it may be")
    return data


def _manifest_of(z: zipfile.ZipFile, kind: Kind) -> Optional[dict]:
    """The manifest, checked, or None when the zip has none (not a project file)."""
    infos = [i for i in z.infolist()[:MAX_ENTRIES + 1] if i.filename == MANIFEST]
    if not infos:
        return None
    if len(infos) > 1:
        raise _damaged(kind, "it has two manifests")
    raw = _bounded(z, infos[0], MANIFEST_MAX_BYTES, kind)
    try:
        m = _json(raw, MANIFEST)
    except ValueError as e:
        raise _damaged(kind, str(e)) from None
    v = m.get("version")
    if (m.get("cct_project") != CONVENTION or isinstance(m.get("cct_project"), bool)
            or not isinstance(m.get("tool"), str) or not _ID.fullmatch(m["tool"])
            or not isinstance(m.get("format"), str) or not _ID.fullmatch(m["format"])
            or not isinstance(v, int) or isinstance(v, bool) or v < 1):
        raise ProjectFileError(_words("not_project", kind), "not_project")
    return m


def _identify(m: dict, kind: Kind) -> None:
    if (m["tool"], m["format"]) == (kind.tool, kind.format):
        if m["version"] > kind.version:
            raise ProjectFileError(_words("newer", kind), "newer")
        return
    other = KINDS.get((m["tool"], m["format"]))
    if other is not None:
        raise ProjectFileError(_words("other", kind, other=other), "other", other)
    raise ProjectFileError(_words("unknown_tool", kind), "unknown_tool")


def read(blob, kind: Kind) -> Project:
    """Open `kind`'s file: the Project, or ProjectFileError with the page's words."""
    z = _open(blob, kind)
    with z:
        infos = z.infolist()
        if len(infos) > min(MAX_ENTRIES, 1 + sum(m.max_count for m in kind.members) + 8):
            raise _damaged(kind, "it holds too many files")
        manifest = _manifest_of(z, kind)
        if manifest is None:
            raise ProjectFileError(_words("not_project", kind), "not_project")
        _identify(manifest, kind)
        seen, counts, members = set(), {}, {}
        for info in infos:
            name = info.filename
            why = _unsafe(name)
            if why:
                raise _damaged(kind, why)
            if name in seen:
                raise _damaged(kind, f"{name} is in it twice")
            seen.add(name)
            if info.is_dir():
                if info.file_size or not any(m.pattern.startswith(name) for m in kind.members):
                    raise _damaged(kind, f"it holds a folder {kind.noun} doesn't: {name}")
                continue
            if name == MANIFEST:
                continue
            if info.flag_bits & 0x1:
                raise _damaged(kind, f"{name} is encrypted")
            if info.compress_type not in _METHODS:
                raise _damaged(kind, f"{name} is packed in a way we don't read")
            member = kind.member_for(name)
            if member is None:
                raise _damaged(kind, f"it holds a file {kind.noun} doesn't: {name}")
            counts[member] = counts.get(member, 0) + 1
            if counts[member] > member.max_count:
                raise _damaged(kind, f"it holds too many files like {name}")
            if info.file_size > member.max_bytes:
                raise _damaged(kind, f"{name} is larger than it may be")
            data = _bounded(z, info, member.max_bytes, kind)
            if member.check is not None:
                try:
                    member.check(name, data)
                except ValueError as e:
                    raise _damaged(kind, str(e)) from None
            members[name] = data
        for member in kind.members:
            if counts.get(member, 0) < member.min_count:
                missing = DESIGN if member.pattern == re.escape(DESIGN) else "board" \
                    if member.pattern == BOARD_PATTERN else f"file like {member.pattern}"
                raise _damaged(kind, f"it has no {missing}")
    design = json.loads(members[DESIGN].decode("utf-8")) if DESIGN in members else {}
    boards = {n[len("boards/"):-len(".cctboard")]: d for n, d in members.items() if re.fullmatch(BOARD_PATTERN, n)}
    return Project(kind, manifest, design, boards, members)


def read_boards(blob, kinds: Optional[Iterable[Kind]] = None) -> dict:
    """The boards of any known type's file ({key: .cctboard bytes}), read and
    checked as that type's own reader does; the design is not opened as this
    app's. kinds limits the types taken (default: every registered one)."""
    allowed = list(kinds) if kinds is not None else list(KINDS.values())
    if not allowed:
        raise ValueError("no file types given")
    first = allowed[0]
    z = _open(blob, max(allowed, key=lambda k: k.max_bytes))
    with z:
        manifest = _manifest_of(z, first)
    if manifest is None:
        raise ProjectFileError(_words("not_project", first), "not_project")
    kind = next((k for k in allowed if (k.tool, k.format) == (manifest["tool"], manifest["format"])), None)
    if kind is None:
        _identify(manifest, first)          # names it, or says another program's
        raise ProjectFileError(_words("unknown_tool", first), "unknown_tool")
    return read(blob, kind).boards


def peek(blob) -> Optional[dict]:
    """The manifest of a CCT project file, or None (anything else). Never raises."""
    try:
        with zipfile.ZipFile(io.BytesIO(bytes(blob))) as z:
            return _manifest_of(z, EBOX)
    except Exception:
        return None


def kind_of(blob) -> Optional[Kind]:
    """The registered file type a file says it is, or None. Never raises."""
    m = peek(blob)
    return KINDS.get((m["tool"], m["format"])) if m else None


def _dumps(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def write(kind: Kind, design, boards: Iterable[bytes] = (), extra: Optional[dict] = None, *,
          version: Optional[int] = None) -> bytes:
    """The file's bytes: the same inputs give the same bytes. design: a dict
    (or its JSON bytes); boards: each .cctboard's bytes (named by key, one
    copy each); extra: {name: bytes} for the type's other members. Checked
    as read() checks them; ValueError (ProjectFileError) when it can't be."""
    version = kind.version if version is None else version
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= kind.version:
        raise ValueError(f"version is 1 to {kind.version}")
    members = {DESIGN: design if isinstance(design, (bytes, bytearray)) else _dumps(design)}
    for b in boards:
        members[f"boards/{hashlib.sha256(b).hexdigest()}.cctboard"] = bytes(b)
    for name, data in (extra or {}).items():
        if name in (MANIFEST, DESIGN) or re.fullmatch(BOARD_PATTERN, name):
            raise ValueError(f"{name} is given its own way")
        members[name] = bytes(data)
    counts = {}
    for name, data in members.items():
        why = _unsafe(name)
        member = kind.member_for(name) if not why else None
        if member is None:
            raise _damaged(kind, why or f"it holds a file {kind.noun} doesn't: {name}")
        counts[member] = counts.get(member, 0) + 1
        if counts[member] > member.max_count:
            raise _damaged(kind, f"it holds too many files like {name}")
        if len(data) > member.max_bytes:
            raise _damaged(kind, f"{name} is larger than it may be")
        if member.check is not None:
            try:
                member.check(name, data)
            except ValueError as e:
                raise _damaged(kind, str(e)) from None
    for member in kind.members:
        if counts.get(member, 0) < member.min_count:
            raise _damaged(kind, f"it needs at least {member.min_count} file(s) like {member.pattern}")
    manifest = {"cct_project": CONVENTION, "tool": kind.tool, "format": kind.format, "version": version}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in [(MANIFEST, _dumps(manifest)), (DESIGN, members.pop(DESIGN))] + sorted(members.items()):
            info = zipfile.ZipInfo(name, date_time=_FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    out = buf.getvalue()
    if len(out) > kind.max_bytes:
        raise ProjectFileError(_words("too_big", kind), "too_big")
    return out


__all__ = ["CONVENTION", "MANIFEST", "DESIGN", "BOARD_PATTERN", "BOARD_MAX_BYTES", "TEXTS", "ProjectFileError",
           "Member", "Kind", "Project", "EBOX", "CCTPCB", "KINDS", "register", "design_member", "boards_member",
           "read", "read_boards", "peek", "kind_of", "write"]
