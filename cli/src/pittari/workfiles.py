"""The files agents worked on, for projects that have no repo to connect.

Choosing them reads no file. `find` goes by name, type and size, so a scan stays quick and a
project that is left out is never opened. It takes every type but media, binaries, keys and
generated files. Once projects are chosen, `clean` reads each file once, leaves out any that isn't
text, and removes the secrets it recognizes. Word, Excel, PowerPoint and PDF files go as they are.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import repos, schema, scrub

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PROJECT_BYTES = 200 * 1024 * 1024
MAX_PROJECT_FILES = 2_000
# A folder too big to walk in this time gives the files found so far.
WALK_SECONDS = 5.0

# Sent as they are. Secrets are removed from text files only.
AS_IS = {".docx", ".xlsx", ".pptx", ".pdf", ".doc", ".xls", ".ppt"}
# Every other file is taken unless its type is below: media, fonts, archives, programs, binary data,
# keys and generated files. A file that turns out not to be text is left out when it's read.
_SKIP_TYPES = set(
    # images, audio and video
    ".png .jpg .jpeg .gif .bmp .tif .tiff .webp .heic .heif .avif .jxl .ico .icns .svg .psd .ai .sketch .fig .xcf .raw .cr2 .nef "
    ".dng .mp3 .wav .flac .aac .ogg .oga .opus .m4a .aif .aiff .mid .midi .wma .mp4 .mov .avi .mkv .webm .m4v .wmv .flv .mpg .mpeg "
    ".3gp "
    # fonts, archives and installers
    ".ttf .otf .woff .woff2 .eot .zip .tar .gz .tgz .bz2 .xz .zst .7z .rar .lz4 .lzma .jar .war .ear .apk .aab .ipa .dmg .iso "
    ".pkg .deb .rpm .msi .whl .egg .gem .nupkg .crate .vsix .xpi "
    # programs and compiled code
    ".exe .dll .so .dylib .a .lib .o .obj .ko .bin .elf .class .pyc .pyo .pyd .wasm .node .sys "
    # binary data, models and 3D or game assets
    ".db .sqlite .sqlite3 .db-wal .db-shm .mdb .accdb .parquet .feather .arrow .avro .orc .npy .npz .pkl .pickle .joblib .h5 .hdf5 "
    ".nc .mat .sav .dta .rds .rdata .pt .pth .ckpt .onnx .safetensors .gguf .ggml .tflite .pb .mlmodel .tfrecord .lmdb .blend .fbx "
    ".glb .usdz .unitypackage .uasset .umap .pck "
    # keys and certificates
    ".pem .key .p12 .pfx .jks .keystore .p8 .ppk .kdbx .kdb .gpg .pgp .asc .der .cer .crt .csr .ovpn .mobileprovision "
    # generated, temporary or machine-written
    ".lock .sum .map .log .tmp .temp .bak .swp .swo .part .crdownload .torrent .lnk .icloud".split()
)
_KEY_NAMES = re.compile(r"^id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?$")
# Types a command line might name. Paths given to a tool as a path are taken whatever their type.
_TEXT = set(
    ".md .mdx .markdown .txt .rst .tex .bib .rtf .org .csv .tsv .json .jsonc .jsonl .ndjson .ipynb .yaml .yml .toml .ini .cfg .conf "
    ".properties .env .xml .html .htm .css .scss .sass .less .eml .ics .vtt .srt .sql .py .r .rmd .qmd .jl .m .mm .js .jsx .mjs .cjs "
    ".ts .tsx .mts .cts .vue .svelte .astro .go .rs .java .kt .kts .scala .groovy .gradle .swift .c .h .cc .cpp .hpp .cs .fs .fsx "
    ".vb .rb .php .pl .lua .sh .bash .zsh .fish .ps1 .bat .ex .exs .erl .hrl .hs .elm .ml .clj .lisp .el .scm .rkt .dart .zig .nim "
    ".cr .d .f90 .sol .v .sv .vhd .tf .hcl .nix .cmake .proto .graphql .gql .applescript .bas .gs .mmd .puml .dot .patch .diff .gd "
    ".tscn .tres .gdshader .godot .shader .hlsl .glsl .wgsl .cginc .prefab .unity .xaml .tpl .snap".split()
)
TYPES = _TEXT | AS_IS

# Installed packages and build output, which no one wrote by hand. Hidden folders are skipped too.
_SKIP_DIRS = set(
    "node_modules bower_components venv env virtualenv site-packages __pycache__ vendor Pods DerivedData dist build out target "
    "coverage htmlcov tmp temp cache logs".split()
)
_BUNDLES = (".app", ".framework", ".xcodeproj", ".xcworkspace", ".photoslibrary", ".egg-info", ".dist-info")
_SKIP_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "composer.lock", "Package.resolved", "go.sum"}
# Env files are hidden, but they're text and go through the same secret rules as the rest.
_ENV_FILE = re.compile(r"^\.env(?:\.[\w.-]+)?$|^\.envrc$")
# Free-form secrets, such as a list of passwords, that no rule could pick out. Code with such a name is kept.
_SECRET_NOTES = re.compile(
    r"(?:^|[-_ .])(?:passwords?|passwd|logins?|recovery[-_ ]?(?:codes?|keys?|kit)|backup[-_ ]?codes?|seed[-_ ]?phrase)(?:$|[-_ .\d])",
    re.I,
)
_NOTES = AS_IS | {".txt", ".md", ".rtf", ".csv", ".tsv"}
# Folders that hold a bit of everything. Only files a session used are taken from these.
_SHARED = {"Desktop", "Documents", "Downloads", "Library", "Dropbox", "OneDrive", "Google Drive", "Projects", "Public"}

_DATALESS = 0x40000000  # macOS: the file is in iCloud only, and opening it would download it

# Tool inputs that name a file, and those that hold a command line.
_PATH_KEYS = {
    "filepath", "path", "file", "filename", "targetfile", "notebookpath", "relativeworkspacepath", "absolutepath", "outputpath",
    "outputfile", "inputpath", "inputfile", "paths", "files", "filepaths",
}  # fmt: skip
_COMMAND_KEYS = {"command", "cmd", "commandline", "script", "input", "patch"}
_TYPES_RE = "|".join(sorted((re.escape(t[1:]) for t in TYPES), key=len, reverse=True))
_IN_COMMAND = re.compile(
    rf"\"([^\"\n]+\.(?:{_TYPES_RE}))\"|'([^'\n]+\.(?:{_TYPES_RE}))'|((?:\\ |[^\s'\"`;|&<>()=,])+\.(?:{_TYPES_RE}))(?![\w.])", re.I
)
_IN_PATCH = re.compile(r"^\*\*\* (?:Add|Update) File: (.+)$", re.M)
_COMMAND_CHARS = 20_000
# Where Cowork shows a chosen folder to a task that runs in its virtual machine.
_COWORK_MOUNT = re.compile(r"^/sessions/[^/]+/mnt/([^/]+)/(.+)$")


@dataclass(frozen=True)
class WorkFile:
    path: str
    name: str  # where it goes in the bundle, under its project
    size: int
    modified: float
    used: bool  # a session named it


@dataclass
class Work:
    """Where one project's files are. `places` maps a folder to the folder it becomes in the bundle."""

    places: dict[str, str] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    files: list[WorkFile] = field(default_factory=list)


def mentioned(steps: Iterable[dict]) -> set[str]:
    """File names in a session's tool calls, as written there. Reads inputs only, never outputs."""
    found: set[str] = set()

    def command(text: str) -> None:
        text = text[:_COMMAND_CHARS]
        found.update(m.group(1).strip() for m in _IN_PATCH.finditer(text))
        found.update((m.group(1) or m.group(2) or m.group(3)).replace("\\ ", " ") for m in _IN_COMMAND.finditer(text))

    for s in steps:
        if s.get("kind") != schema.TOOL_CALL:
            continue
        value = s.get("tool_input")
        if isinstance(value, str) and value[:1] == "{":
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if isinstance(value, str):
            command(value)
        elif isinstance(value, dict):
            for key, v in value.items():
                key = key.replace("_", "").lower()
                for item in v if isinstance(v, list) else [v]:
                    if not isinstance(item, str):
                        continue
                    if key in _PATH_KEYS and len(item) < 1024 and "\n" not in item:
                        found.add(item)
                    elif key in _COMMAND_KEYS:
                        command(item)
    return found


def _shared(root: str, others: set[str]) -> bool:
    """True for a folder that holds more than one project's work, such as the home folder."""
    home = os.path.realpath(os.path.expanduser("~"))
    parent = os.path.dirname(root)
    if parent in (root, "/", "/private", "/Volumes") or home == root or home.startswith(root + os.sep):
        return True
    if (parent == home and os.path.basename(root) in _SHARED) or os.path.basename(root) == "com~apple~CloudDocs":
        return True
    # Two repos or other projects directly inside make it a folder of projects, such as ~/code.
    try:
        with os.scandir(root) as entries:
            inside = sum(
                1
                for e in entries
                if e.is_dir(follow_symlinks=False) and (e.path in others or os.path.exists(os.path.join(e.path, ".git")))
            )
    except OSError:
        return True
    return inside > 1


def _wanted_dir(name: str) -> bool:
    return not name.startswith(".") and name not in _SKIP_DIRS and not name.endswith(_BUNDLES)


def _wanted_file(name: str) -> bool:
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    if _ENV_FILE.match(name):
        return True
    if name.startswith((".", "~$")) or name in _SKIP_NAMES or stem.endswith((".min", "-lock", ".lock")):
        return False
    if ext in _SKIP_TYPES or _KEY_NAMES.match(name):
        return False
    return not (ext in _NOTES and _SECRET_NOTES.search(stem))


def _stat(path: str) -> os.stat_result | None:
    """Details of a real, downloaded file small enough to take. None for anything else, links included."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_FILE_BYTES or getattr(st, "st_flags", 0) & _DATALESS:
        return None
    return st


def _git_files(root: str) -> list[str] | None:
    """Files in a checkout that its .gitignore doesn't leave out. Reads no history."""
    try:
        r = subprocess.run(
            ["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return [os.fsdecode(p) for p in r.stdout.split(b"\0") if p] if r.returncode == 0 else None


def _walk(root: str, others: set[str]) -> Iterable[str]:
    """Paths inside a folder, leaving out other projects, other checkouts and what nobody wrote."""
    stop = time.monotonic() + WALK_SECONDS
    todo = [root]
    while todo and time.monotonic() < stop:
        here = todo.pop(0)  # nearest the top first, where a person keeps what matters
        try:
            with os.scandir(here) as entries:
                found = list(entries)
        except OSError:
            continue
        if here != root and any(e.name == ".git" for e in found):
            continue
        for e in found:
            try:
                if e.is_dir(follow_symlinks=False):
                    if _wanted_dir(e.name) and e.path not in others:
                        todo.append(e.path)
                elif _wanted_file(e.name):
                    yield e.path
            except OSError:
                continue


def _used_files(root: str, names: set[str], others: set[str]) -> set[str]:
    """The files in `root` that sessions named, by the same rules as a walk of it."""
    found = set()
    for name in names:
        if m := _COWORK_MOUNT.match(name):
            if m.group(1) != os.path.basename(root):
                continue
            name = m.group(2)
        path = os.path.normpath(os.path.join(root, os.path.expanduser(name)))
        folder = os.path.realpath(os.path.dirname(path))  # a link can't lead out of the folder
        path = os.path.join(folder, os.path.basename(path))
        if not path.startswith(root + os.sep) or not _wanted_file(os.path.basename(path)) or _stat(path) is None:
            continue
        between = os.path.relpath(folder, root).split(os.sep) if folder != root else []
        above = [os.path.join(root, *between[: i + 1]) for i in range(len(between))]
        if all(map(_wanted_dir, between)) and not any(a in others or os.path.exists(os.path.join(a, ".git")) for a in above):
            found.add(path)
    return found


def find(work: Work, others: Iterable[str] = ()) -> list[WorkFile]:
    """List a project's files: those its sessions used, then the rest of its folder, newest first.

    `others` are the folders of other projects, whose files go with those projects or not at all.
    """
    not_mine = {os.path.realpath(o) for o in others}
    files: dict[str, WorkFile] = {}
    for place, becomes in work.places.items():
        root = os.path.realpath(place)
        if not os.path.isdir(root):
            continue
        checkout = repos.in_checkout(root)
        ident = repos.identify(root) if checkout else None
        if checkout and (ident is None or ident["repo_id"]):
            continue  # it has a repo to connect, or git isn't here to say
        used = _used_files(root, work.used, not_mine)
        paths: set[str] = set(used)
        if not _shared(root, not_mine):
            listed = _git_files(root) if checkout else None
            if listed is None:
                paths.update(_walk(root, not_mine))
            else:
                for rel in listed:
                    *folders, name = rel.split("/")
                    if _wanted_file(name) and all(map(_wanted_dir, folders)):
                        paths.add(os.path.join(root, *folders, name))
        for path in paths:
            st = _stat(path)
            name = "/".join(filter(None, (becomes, os.path.relpath(path, root).replace(os.sep, "/"))))
            if st and path not in files and scrub.clean_text(name) == name:
                files[path] = WorkFile(path, name, st.st_size, st.st_mtime, path in used)

    kept: list[WorkFile] = []
    total = 0
    for f in sorted(files.values(), key=lambda f: (not f.used, -f.modified, f.name)):
        if len(kept) == MAX_PROJECT_FILES:
            break
        if total + f.size <= MAX_PROJECT_BYTES:
            kept.append(f)
            total += f.size
    return kept


@dataclass
class Packed:
    """One file after cleaning. `reason` is set when it was left out, and then nothing was written."""

    sha256: str = ""
    size: int = 0
    secrets: int = 0
    reason: str = ""


# Starting more processes takes about half a second, so a small upload does without them.
_POOL_BYTES = 4 * 1024 * 1024


def _clean_to(path: str, out: str) -> Packed:
    counts: dict[str, int] = {}
    try:
        data = clean(path, counts)
    except Unchecked as e:
        return Packed(reason=str(e))
    except Exception as e:  # one odd file must not stop the upload
        return Packed(reason=type(e).__name__)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return Packed(hashlib.sha256(data).hexdigest(), len(data), sum(counts.values()))


def clean_all(jobs: list[tuple[WorkFile, Path]], done: Callable[[int], None] | None = None) -> list[Packed]:
    """Clean each file into its own path, on several cores when there is enough to do."""
    done = done or (lambda size: None)
    results: list[Packed | None] = [None] * len(jobs)
    workers = min(os.cpu_count() or 1, 8, len(jobs))
    if workers > 1 and sum(f.size for f, _ in jobs) >= _POOL_BYTES:
        pool = ProcessPoolExecutor(workers)
        try:
            # Largest first, so no core is left with a big one at the end.
            order = sorted(range(len(jobs)), key=lambda i: -jobs[i][0].size)
            running = {pool.submit(_clean_to, jobs[i][0].path, str(jobs[i][1])): i for i in order}
            for future in as_completed(running):
                i = running[future]
                try:
                    results[i] = future.result()
                except BrokenProcessPool:
                    results[i] = Packed(reason="can't be read")
                done(jobs[i][0].size)
        finally:
            pool.shutdown(cancel_futures=True)
    else:
        for i, (f, out) in enumerate(jobs):
            results[i] = _clean_to(f.path, str(out))
            done(f.size)
    return [r or Packed(reason="can't be read") for r in results]


class Unchecked(Exception):
    """This file can't be read as text, so it stays here."""


def clean(path: str, found: dict[str, int] | None = None) -> bytes:
    """A file's contents with its secrets removed. Raises Unchecked when that can't be done."""
    with open(path, "rb") as f:
        data = f.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise Unchecked("too large")
    if os.path.splitext(path)[1].lower() in AS_IS:
        return data
    counts: dict[str, int] = {}
    out = _clean_plain(data, counts)
    if found is not None:
        for name, n in counts.items():
            found[name] = found.get(name, 0) + n
    return out


NOT_TEXT = "not text"
# Bytes that text hardly ever holds: controls other than tab, newlines, form feed and escape.
_CONTROL = bytes(b for b in range(32) if b not in (9, 10, 12, 13, 27))


def _looks_binary(head: bytes) -> bool:
    return b"\0" in head or len(head.translate(None, _CONTROL)) < len(head) * 0.95


def _clean_plain(data: bytes, counts: dict[str, int]) -> bytes:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encoding = "utf-16"
    elif _looks_binary(data[:8192]):
        raise Unchecked(NOT_TEXT)
    else:
        encoding = "utf-8"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding = "latin-1"  # any byte decodes and goes back unchanged
        text = data.decode(encoding)
    cleaned = scrub.clean(text, counts)
    return cleaned.encode(encoding) if counts else data
