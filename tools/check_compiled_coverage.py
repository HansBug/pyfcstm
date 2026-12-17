"""Enforce coverage of changed simulation statements and branch destinations."""

import argparse
import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

_COMPILED = "pyfcstm/simulate/compiled/"
_SHARED = {
    "pyfcstm/simulate/" + module + ".py" for module in ("__init__", "base", "_events", "runtime")
} | {
    "pyfcstm/render/" + module + ".py" for module in ("c_kernel", "c_kernel_engine", "c_runtime")
}


def changed_lines(diff):
    changes = defaultdict(set)
    name = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            name = line[6:]
        if line.startswith("@@") and name in _SHARED:
            match = re.match(r"@@ -[0-9,]+ \+(\d+)(?:,(\d+))? @@", line)
            start, count = match.groups()
            changes[name].update(range(int(start), int(start) + int(count or 1)))
    return changes


def _relative(file):
    path = file.replace("\\", "/")
    match = re.search(r"(?:^|/)(pyfcstm/(?:simulate|render)/.*\.py)$", path)
    return match.group(1) if match else path


def measure(reports, changes, required):
    totals, hit = set(), set()
    files = set()
    for report in reports:
        if not report["meta"]["branch_coverage"]:
            raise ValueError("Expected coverage.py branch data")
        observed = set()
        for file, info in report["files"].items():
            path = _relative(file)
            if not path.startswith(_COMPILED) and path not in changes:
                continue
            observed.add(path)
            files.add(path)
            for status in ("executed", "missing"):
                entries = [(line,) for line in info[status + "_lines"]]
                entries.extend(tuple(arc) for arc in info[status + "_branches"])
                for point in entries:
                    if path.startswith(_COMPILED) or point[0] in changes[path]:
                        key = (path,) + point
                        totals.add(key)
                        if status == "executed":
                            hit.add(key)
        if required - observed:
            raise ValueError(f"Incomplete coverage report: {sorted(required - observed)}")
    if not totals or not any(len(item) == 3 for item in totals) or changes.keys() - files:
        raise ValueError("Empty coverage or missing changed modules")
    return totals, totals - hit


def self_check():
    file = _COMPILED + "runtime.py"
    changes = changed_lines("+++ b/pyfcstm/simulate/base.py\n@@ -1,0 +3,2 @@\n@@ -8 +9 @@")
    assert changes == {"pyfcstm/simulate/base.py": {3, 4, 9}}

    def report(branch, missing):
        return {"meta": {"branch_coverage": True}, "files": {
            file: dict(executed_lines=[1, 2], missing_lines=[], executed_branches=[branch],
                       missing_branches=[missing])}}

    left = report([1, 2], [1, 3])
    right = report([1, 3], [1, 2])
    assert measure([left], {}, {file})[1] == {(file, 1, 3)}
    assert measure([left, right], {}, {file})[1] == set()
    for reports in ([], [{"meta": {"branch_coverage": False}}], [dict(left, files={})]):
        try:
            measure(reports, {}, {file})
        except ValueError:
            # ValueError: missing branch mode, modules or data must make a gate fail.
            continue
        raise AssertionError("Accepted an incomplete report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--base")
    parser.add_argument("reports", nargs="*", type=Path)
    args = parser.parse_args()
    if args.check:
        self_check()
        print("Compiled coverage self-check passed")
    if args.reports:
        if not args.base:
            parser.error("--base is required to check changed lines")
        diff = subprocess.check_output(
            ["git", "diff", "-U0", "--no-renames", args.base, "HEAD", "--", "pyfcstm"],
            encoding="utf-8",
        )
        required = {p.as_posix() for p in Path(_COMPILED).rglob("*.py")}
        data = [json.loads(path.read_text(encoding="utf-8")) for path in args.reports]
        points, missing = measure(data, changed_lines(diff), required)
        for size, label in ((2, "statements"), (3, "branch destinations")):
            total = sum(len(item) == size for item in points)
            uncovered = sum(len(item) == size for item in missing)
            print(f"{label}: {total - uncovered}/{total} across {len(data)} reports")
        for path, *location in sorted(missing):
            print(f"Missing {path} " + " -> ".join(map(str, location)))
        if missing:
            raise SystemExit("Incomplete compiled simulation coverage")
    elif not args.check:
        parser.error("Supply coverage reports or --check")


if __name__ == "__main__":
    main()
