"""Package a skill under skill/<name>/ into a .skill file (a zip) for installation.

    python package_skill.py case-screening            -> dist/case-screening.skill
    python package_skill.py case-screening --out /tmp

Why this exists: case-screening ships a snapshot of diseases.json and travel_alerts.json so
it still works offline. That snapshot duplicates committed data and goes stale, so it is
never committed; it is added here, at packaging time, from the repo's current files. Tests
and caches are left out of the package.
"""
import argparse
import datetime
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL_DIR = ROOT / "skill"
# Skills whose scripts fall back to a bundled snapshot in data/.
SNAPSHOT_SKILLS = {"case-screening"}
SNAPSHOT_FILES = ["diseases.json", "travel_alerts.json"]
EXCLUDED_PARTS = {"tests", "__pycache__", "data", ".pytest_cache"}
EXCLUDED_NAMES = {".DS_Store"}


def skill_files(skill_path):
    """Files to package, as paths relative to the skill folder, sorted."""
    files = []
    for p in sorted(skill_path.rglob("*")):
        rel = p.relative_to(skill_path)
        if p.is_file() and not (set(rel.parts) & EXCLUDED_PARTS) and p.name not in EXCLUDED_NAMES:
            files.append(rel)
    return files


def package(name, out_dir, data_dir=ROOT, today=None):
    """Write <out_dir>/<name>.skill and return its path."""
    skill_path = SKILL_DIR / name
    if not (skill_path / "SKILL.md").is_file():
        raise SystemExit(f"skill/{name}/SKILL.md not found")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{name}.skill"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in skill_files(skill_path):
            z.write(skill_path / rel, f"{name}/{rel.as_posix()}")
        if name in SNAPSHOT_SKILLS:
            today = today or datetime.datetime.now(
                datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
            for f in SNAPSHOT_FILES:
                z.write(Path(data_dir) / f, f"{name}/data/{f}")
            z.writestr(f"{name}/data/SNAPSHOT_DATE", today + "\n")
    return target


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("name", help="folder name under skill/")
    p.add_argument("--out", default=str(ROOT / "dist"), help="output folder (default: dist/)")
    a = p.parse_args(argv)
    print(package(a.name, a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
