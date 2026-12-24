"""Fails if Git would contain vendor data, extracts or session logs.

Works with allow lists: new file types and folders must be added deliberately.
Usage: check_no_vendor_data.py [--staged | --history]
"""
import re
import subprocess
import sys

ALLOWED_DIRS = ("ecu_loop/", "web/", "tests/", "tools/", "docs/", "patches/", "profiles/demo/", ".claude/skills/", ".agents/skills/", ".githooks/", ".github/")
ALLOWED_ROOT = {"start.cmd", ".gitignore", ".gitattributes", "README.md", "LICENSE", "AGENTS.md", "CLAUDE.md", "REQUIREMENTS.md", "DECISIONS.md", "OPEN_QUESTIONS.md", "pyproject.toml"}
ALLOWED_EXT = {".py", ".md", ".js", ".css", ".html", ".svg", ".png", ".webmanifest", ".json", ".dbc", ".toml", ".yml", ".patch", ""}
MAX_BYTES = 300_000
MAGIC = (b"\x1f\x8b", b"PK\x03\x04", b"\x78\x9c", b"SQLite format 3")
# Object names from the MCD databases. Split so that this file does not report itself.
NAMES = re.compile(("BV_Ac" + r"tuaFor|EV_(ESou" + r"nd|Ac" + r"tua|PAS" + r"D)|LL_Ac" + r"tua|DTC" + r"DOP_|DO" + r"P_TEXTTABLE").encode())
VIN = re.compile(rb"\bW[PV][01W][A-Z0-9]{14}\b")


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def problems(path, blob):
    ext = "." + path.rsplit(".", 1)[1] if "." in path.rsplit("/", 1)[-1][1:] else ""
    if not (path in ALLOWED_ROOT or path.startswith(ALLOWED_DIRS)):
        yield "folder not allowed"
    if path not in ALLOWED_ROOT and ext.lower() not in ALLOWED_EXT:
        yield f"file type {ext} not allowed"
    if len(blob) > MAX_BYTES:
        yield f"{len(blob)} bytes, too large"
    if blob.startswith(MAGIC):
        yield "archive or database format"
    if NAMES.search(blob):
        yield "contains an object name from the MCD databases"
    if VIN.search(blob):
        yield "contains a VIN"


def entries(mode):
    if mode == "--history":
        for line in git("rev-list", "--objects", "--all").decode().splitlines():
            sha, _, path = line.partition(" ")
            if path and git("cat-file", "-t", sha).strip() == b"blob":
                yield path, git("cat-file", "blob", sha)
        return
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z") if mode == "--staged" else git("ls-files", "-z")
    for path in filter(None, names.decode().split("\0")):
        yield path, git("show", f":{path}")


def main():
    found = [(p, why) for p, blob in entries(sys.argv[1] if len(sys.argv) > 1 else "") for why in problems(p, blob)]
    for path, why in found:
        print(f"BLOCKED {path}: {why}")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
