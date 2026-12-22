"""Build a clean, versioned release archive (zip + SHA-256 checksum).

Excludes runtime artifacts (.env, *.db, data/uploads, data/samples, reports, .venv, __pycache__)
so the release installs as a brand-new, sample-free application.

Usage:
    python -m tools.build_release
    python -m tools.build_release --out dist
"""

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

from app import __version__

INCLUDE_ROOTS = ("app", "tools", "tests")
INCLUDE_FILES = (
    "README.md",
    "CHANGELOG.md",
    "requirements.txt",
    ".env.example",
    ".gitignore",
    ".dockerignore",
    "Dockerfile",
    "docker-compose.yml",
)
EXCLUDE_PARTS = {"__pycache__", ".pytest_cache", ".venv", "venv", ".git", "dist", "reports"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".db-journal"}


def _should_include(rel_path: Path) -> bool:
    if any(part in EXCLUDE_PARTS for part in rel_path.parts):
        return False
    if rel_path.suffix.lower() in EXCLUDE_SUFFIXES:
        return False
    if rel_path.name == ".env":
        return False
    return True


def build_release(root: Path | None = None, out_dir: Path | None = None, version: str = __version__) -> tuple[Path, Path]:
    project_root = (root or Path(__file__).resolve().parent.parent).resolve()
    target_dir = (out_dir or project_root / "dist").resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    stem = f"gst_inbox-v{version}"
    archive_path = target_dir / f"{stem}.zip"
    checksum_path = target_dir / f"{stem}.sha256"

    files_to_pack: list[Path] = []
    for name in INCLUDE_FILES:
        p = project_root / name
        if p.is_file():
            files_to_pack.append(p)
    for folder in INCLUDE_ROOTS:
        base = project_root / folder
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if p.is_file() and _should_include(p.relative_to(project_root)):
                    files_to_pack.append(p)

    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(set(files_to_pack)):
            rel = file_path.relative_to(project_root)
            zf.write(file_path, arcname=str(Path(stem) / rel))

    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    checksum_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    return archive_path, checksum_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--version", default=__version__)
    args = parser.parse_args(argv)
    archive_path, checksum_path = build_release(out_dir=args.out, version=args.version)
    print(f"Built release archive: {archive_path}")
    print(f"SHA-256 checksum:      {checksum_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
