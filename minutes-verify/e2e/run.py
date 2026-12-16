#!/usr/bin/env python3
"""BCS minutes lab. Run from the checkout with ME_DIR outside it."""
import argparse
import os
from pathlib import Path
import sys
import traceback
from zipfile import ZIP_DEFLATED, ZipFile

sys.dont_write_bytecode = True

import box
from common import HERE, ROOT, Problem, digest, env, read, require, save, write
import native
import report

FILES = ("README.md", "checks.md", "example.json", "run.py", "common.py",
         "native.py", "cards.py", "box.py", "report.py", "test_e2e.py")


def pack(destination):
    require(not destination.is_relative_to(ROOT))
    with ZipFile(destination, "x", compression=ZIP_DEFLATED) as archive:
        for name in FILES:
            source = HERE / name
            require(not source.is_symlink())
            archive.write(source, f"minutes-verify/e2e/{name}")


def workdir(init):
    work = Path(env("ME_DIR")).expanduser().resolve()
    require(not work.is_relative_to(ROOT))
    if init:
        work.mkdir(mode=0o700)
        write(work / "cases.jsonl", "")
        save(work / "lab.json", {"kit": version()})
    require(work.is_dir() and work.stat().st_uid == os.getuid() and not work.stat().st_mode & 0o077)
    require(read(work / "lab.json")["kit"] == version(), "mismatch")
    return work


def version():
    return digest([(name, (HERE / name).read_text(encoding="utf-8")) for name in FILES])


def phase(work, name, action):
    # Never replace failed observations with retries or reuse scores for a new run.
    state = work / (name + ".json")
    require(not state.exists(), "mismatch")
    with state.open("x") as handle:
        handle.write('{"error":"incomplete"}')
    try:
        result = action(work)
    except Exception as exc:
        write(work / (name + ".log"), traceback.format_exc())
        result = {"error": exc.code if isinstance(exc, Problem) else "unexpected"}
        print(name, result["error"], flush=True)
    save(state, result)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "check", "run", "model", "box", "report", "pack"])
    args = parser.parse_args()
    if args.command == "pack":
        pack(Path(env("ME_ZIP")).resolve())
        return 0
    work = workdir(args.command == "init")
    if args.command == "init":
        report.render(work)
        print("Initialized. Fill cases.jsonl and set ME_* as described in README.md.")
        return 0
    if args.command == "check":
        cases = box.manifest(work)
        box.url(env("ME_BOX_URL"), origin=True)
        for c in cases:
            box.headers(c["auth"])
            if "deny" in c:
                require(box.headers(c["deny"]) != box.headers(c["auth"]))
            if "brief" in c and "auth" in c["brief"]:
                box.headers(c["brief"]["auth"])
        for family in box.FAMILIES:
            print(family, sum(c["family"] == family for c in cases))
        print("Manifest and header syntax only. No network calls.")
        return 0
    # Invalidate an old report even if this invocation is interrupted.
    write(work / "REPORT.md", "# INCOMPLETE\n")
    if args.command in ("run", "model"):
        phase(work, "model", native.run)
    if args.command in ("run", "box"):
        phase(work, "box", box.run)
    return report.render(work)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Problem, KeyError, ValueError, TypeError, OSError) as exc:
        print("STOP", exc.code if isinstance(exc, Problem) else type(exc).__name__,
              "See README.md. Do not share raw logs.", file=sys.stderr)
        sys.exit(2)
