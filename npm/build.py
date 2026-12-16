"""Builds the CLI as a program for this computer and wraps it as an npm package.

    cli/.venv/bin/python npm/build.py

Writes npm/dist/cli-<os>-<arch>/, the package @pittari/cli-<os>-<arch>, and prints its path.
The main package, npm/pittari, runs whichever of these npm installed. A build only ever runs on
the kind of computer that made it, so each one is built on its own (see .github/workflows/publish-npm.yml).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MAIN = json.loads((HERE / "pittari" / "package.json").read_text(encoding="utf-8"))

# Node's names for the system and the chip, which npm matches against `os` and `cpu`.
SYSTEMS = {"Darwin": "darwin", "Linux": "linux", "Windows": "win32"}
CHIPS = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}

# Parts of pyarrow the CLI never loads: it only builds tables and reads and writes Parquet files.
# Together they are a third of the download. The self-test fails the build if one turns out to be needed.
UNUSED_MODULES = [
    "pyarrow.flight", "pyarrow._flight", "pyarrow.gandiva", "pyarrow.orc", "pyarrow._orc", "pyarrow.cuda",
    "pyarrow._cuda", "pyarrow.tests", "pyarrow._azurefs", "pyarrow._gcsfs", "pyarrow._s3fs", "pyarrow._hdfs",
]  # fmt: skip
UNUSED_FILES = re.compile(
    r"arrow_flight|arrow_python_flight|arrow_s3|gandiva"  # libraries, whatever the system calls them
    r"|^_(flight|s3fs|gcsfs|azurefs|hdfs|orc|cuda)\."  # the pyarrow modules that load them
    r"|\.(pyx|pxd|h|hpp|cc|cmake)$"  # sources and headers
)


def target() -> str:
    try:
        return f"{SYSTEMS[platform.system()]}-{CHIPS[platform.machine().lower()]}"
    except KeyError:
        sys.exit(f"No npm name for {platform.system()} {platform.machine()}.")


def version() -> str:
    sys.path.insert(0, str(ROOT / "cli" / "src"))
    from pittari import __version__

    if MAIN["version"] != __version__:
        sys.exit(f"npm/pittari/package.json says {MAIN['version']}, the CLI says {__version__}. Make them match.")
    return __version__


def freeze(work: Path) -> Path:
    """Runs PyInstaller. Returns the folder holding the program and everything it loads."""
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--onedir", "--name", "pittari", "--console",
        "--paths", str(ROOT / "cli" / "src"),
        "--collect-data", "pittari",  # the rubric and the fonts
        "--distpath", str(work / "dist"), "--workpath", str(work / "work"), "--specpath", str(work),
        *(part for name in UNUSED_MODULES for part in ("--exclude-module", name)),
        str(HERE / "entry.py"),
    ]  # fmt: skip
    subprocess.run(command, check=True)
    return work / "dist" / "pittari"


def copy_without_links(frozen: Path, to: Path) -> None:
    """Copies the program's folder with no links in it, since npm leaves links out of a package.

    PyInstaller keeps one copy of each library and links to it from where the program looks for it,
    which is the top of `_internal`. So a linked file goes where its shortest link was and nowhere else.
    A linked folder is dropped: those only exist for macOS's framework layout.
    """
    frozen = frozen.resolve()  # so a link's target and the file itself are spelled the same way
    files = [p for p in frozen.rglob("*") if not p.is_dir() and not _under_linked_folder(p, frozen)]
    links: dict[Path, list[Path]] = {}
    for path in files:
        if path.is_symlink():
            links.setdefault(path.resolve(), []).append(path)
    home = {target: min(found, key=lambda p: (len(p.parts), str(p))) for target, found in links.items()}
    for path in files:
        if UNUSED_FILES.search(path.name):
            continue
        if path.is_symlink() and home[path.resolve()] != path:
            continue  # a longer link to a file that already has its place
        if not path.is_symlink() and path in home:
            continue  # lives where its link was
        (to / path.relative_to(frozen)).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path.resolve(), to / path.relative_to(frozen))


def _under_linked_folder(path: Path, frozen: Path) -> bool:
    return any(parent.is_symlink() for parent in path.parents if frozen in parent.parents)


def package(frozen: Path, name: str, ver: str) -> Path:
    out = HERE / "dist" / f"cli-{name}"
    shutil.rmtree(out, ignore_errors=True)
    copy_without_links(frozen, out / "bin")
    shutil.copy(ROOT / "LICENSE", out / "LICENSE")
    system, chip = name.split("-")
    manifest = {
        "name": f"@pittari/cli-{name}",
        "version": ver,
        "description": f"The Pittari CLI built for {name}. Install `pittari`, which picks the right build.",
        "homepage": MAIN["homepage"],
        "license": MAIN["license"],
        "os": [system],
        "cpu": [chip],
        "files": ["bin", "LICENSE"],
    }
    (out / "package.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return out


def check(out: Path, ver: str) -> None:
    """The copy that will be published has to run, not just the one PyInstaller made."""
    program = out / "bin" / ("pittari.exe" if sys.platform == "win32" else "pittari")
    said = subprocess.run([str(program), "--version"], capture_output=True, text=True, check=True).stdout.strip()
    if said != f"pittari {ver}":
        sys.exit(f"The build says {said!r}, expected 'pittari {ver}'.")
    # See entry.py. It reads nothing on this computer.
    subprocess.run([str(program)], env={**os.environ, "PITTARI_SELF_TEST": "1"}, check=True)
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"{size:.0f} MB unpacked", file=sys.stderr)
    if any(p.is_symlink() for p in out.rglob("*")):
        sys.exit("The package still has links in it, which npm would leave out.")


def main() -> None:
    name, ver = target(), version()
    if name not in {dep.removeprefix("@pittari/cli-") for dep in MAIN["optionalDependencies"]}:
        sys.exit(f"npm/pittari/package.json doesn't list a build for {name}.")
    with tempfile.TemporaryDirectory() as work:
        out = package(freeze(Path(work)), name, ver)
    check(out, ver)
    print(out)


if __name__ == "__main__":
    main()
