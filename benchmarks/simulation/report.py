"""Check matched simulation work and report each workload independently."""

import argparse
import csv
import json
import math
import statistics
from pathlib import Path

from .workloads import COMPILERS, MODELS, PROFILES, case_lengths, expected


def _must_reject(call, *args):
    try:
        call(*args)
    except ValueError:
        # ValueError: a deliberately corrupted sample must be rejected.
        return
    raise AssertionError(f"Accepted invalid data in {call.__name__}")


def _check_evidence():
    row = dict(digest="a" * 64, reference_digest="a" * 64, candidate_ns=100, reference_ns=96,
               standalone_ns=95, pack_ns=114, verify_ns=11, rss=4096, handles=6)
    windows = [dict(row, window=i, committed=(i + 1) * 16) for i in range(3)]
    cases = [dict(row, first=0, cases=4096, prefix_ticks=8192, committed=4096 * 130),
             dict(row, first=4096, cases=2, prefix_ticks=4, committed=260)]
    assert stress(windows, cases, 3, 16, 4098)[0]["passed"]
    for change in (dict(window=2), dict(committed=32), dict(rss=0), dict(candidate_ns=0),
                   dict(digest="b" * 64)):
        _must_reject(stress, [dict(windows[0], **change), *windows[1:]], cases, 3, 16, 4098)
    for change in (dict(first=4095), dict(committed=256), dict(prefix_ticks=2),
                   dict(verify_ns=0), dict(standalone_ns=0), dict(pack_ns=0)):
        _must_reject(stress, windows, [cases[0], dict(cases[1], **change)], 3, 16, 4098)
    _must_reject(stress, windows[:-1], cases, 3, 16, 4098)
    _must_reject(stress, windows, cases[:-1], 3, 16, 4098)
    slower = [dict(case, standalone_ns=75) for case in cases]
    assert [row["passed"] for row in stress(windows, slower, 3, 16, 4098)] == [True, True, False]

    miss = dict(cache="miss", sha256="f" * 64, build_ns=42, configure_ns=9, spawned=["cmake", "ninja"],
                total_ns=100, process_ns=200, create_ns=1, reuse_ns=2, parse_ns=1, prepare_ns=97,
                first_tick_ns=1, load_ns=1, render_ns=40, compiler_id="GNU", version="13.2")
    disk = dict(miss, cache="disk", spawned=[], build_ns=0, configure_ns=0)
    startup = dict(miss=miss, disk=disk, direct_ns=41, executable_ns=44, rule=["cc", "-shared"])
    validate_startup(startup)
    for change in (dict(cache="miss"), dict(build_ns=1), dict(spawned=["cc"]),
                   dict(sha256="e" * 64), dict(create_ns=0)):
        _must_reject(validate_startup, dict(startup, disk=dict(disk, **change)))
    _must_reject(validate_startup, dict(startup, direct_ns=0))
    _must_reject(validate_startup, dict(startup, miss=dict(miss, build_ns=0)))
    _must_reject(validate_startup, dict(startup, rule=[]))
    check_work(dict(kind="cases", cases=256, length=16, workload="256x16", ticks=4608,
                    prefix_ticks=512, repeat=256), 1 << 20)
    for change in (dict(ticks=4096), dict(prefix_ticks=0), dict(repeat=255), dict(length=128)):
        _must_reject(check_work, dict(dict(kind="cases", cases=256, length=16, workload="256x16",
                                          ticks=4608, prefix_ticks=512, repeat=256), **change), 1 << 20)

    single = dict(kind="observed", workload="256x16-step-trace", ticks=4608, prefix_ticks=512, repeat=1)
    repeated = dict(single, workload="256x16-step-trace-repeated", repeat=256)
    check_work(single, 1 << 20)
    check_work(repeated, 1 << 20)
    for change in (dict(repeat=1), dict(repeat=255), dict(ticks=4096), dict(prefix_ticks=0)):
        _must_reject(check_work, dict(repeated, **change), 1 << 20)
    _must_reject(check_work, dict(single, repeat=256), 1 << 20)


def self_check():
    """A missing pair or failure must remain visible even when the mean looks good."""
    _check_evidence()
    row = dict(model="machine", kind="binding", core=0, pair=0,
               reference_a=100, reference_b=100, candidate_a=102, candidate_b=100,
               committed=16, ticks=16, repeat=1, digest="abc", reference_digest="abc")
    complete = [dict(row, pair=i) for i in range(3)]
    assert statistics_for(complete, [0], 3)["passed"]
    # A single slow group fails the pooled ratio. A large, very fast
    # reference in one group can conceal two slow groups in the median.
    slow = [*complete[:2], dict(complete[2], candidate_a=500)]
    skewed = [dict(r, candidate_a=135) for r in complete[:2]] + [
        dict(complete[2], reference_a=1000, candidate_a=1000)]
    for values in (slow, skewed):
        result = statistics_for(values, [0], 3)
        assert not result["passed"] and (result["median"] < 0.9) != (result["pooled"] < 0.9)
    build = [dict(r, kind="build", configured=0, candidate_a=125) for r in complete]
    assert not statistics_for(build, [0], 3)["passed"]
    bad_rows = [
        [], complete[1:], complete + [row], [dict(row, digest="changed"), *complete[1:]],
        [dict(row, committed=15), *complete[1:]], [dict(row, candidate_b=0), *complete[1:]],
        [dict(row, reference_b=""), *complete[1:]], [dict(r, kind="many") for r in complete],
        [dict(r, configured=1) for r in build], [dict(r, candidate_b=-1) for r in build],
    ]
    for values in bad_rows:
        try:
            statistics_for(values, [0], 3)
        except ValueError:
            # ValueError: incomplete controls, failed work and empty datasets are invalid.
            continue
        raise AssertionError(f"Accepted invalid pairs: {values!r}")
    try:
        summarize([], {("binding", "model", "feedback")}, [0], 3)
    except ValueError:
        # ValueError: missing entire workloads must fail even when the CSV has a header.
        return
    raise AssertionError("Accepted a missing workload")


def percentile(values, fraction):
    """Nearest-rank percentile of independent pair ratios."""
    return sorted(values)[max(math.ceil(len(values) * fraction) - 1, 0)]


def statistics_for(rows, cores, rounds, control="reference"):
    """All times are sums of both sides of each balanced ABBA or BAAB pair."""
    required = {(core, i) for core in cores for i in range(rounds)}
    if not rows or len(rows) != len(required) or {
            (int(r["core"]), int(r["pair"])) for r in rows} != required:
        raise ValueError("Missing or duplicate measured pairs")
    kind = rows[0]["kind"]
    build = kind == "build"
    ratios, references, candidates = [], [], []
    total = 0
    for row in rows:
        if row["kind"] != kind or not row["digest"] or row["digest"] != row["reference_digest"]:
            raise ValueError("Inconsistent control output")
        ticks = int(row["ticks"])
        repeat = int(row["repeat"])
        if ticks < 1 or repeat < 1 or int(row["committed"]) != ticks:
            raise ValueError("Only completed work is eligible")
        if build and int(row["configured"]) != 0:
            raise ValueError("Expected a configured build tree")
        times = {}
        keys = ["candidate", "reference"]
        if kind in ("cases", "many", "small", "observed"):
            keys.append("standalone")
        for name in keys:
            first, second = (int(row.get(name + "_" + suffix, 0)) for suffix in ("a", "b"))
            if min(first, second) < 1:
                raise ValueError(f"Missing successful timings for {name}")
            times[name] = first + second
        total += 2 * ticks * repeat
        candidates.append(times["candidate"])
        references.append(times[control])
        ratios.append(candidates[-1] / references[-1] if build else references[-1] / candidates[-1])
    median = statistics.median(ratios)
    pooled = sum(candidates) / sum(references) if build else sum(references) / sum(candidates)
    passed = max(median, pooled) <= 1.10 if build else min(median, pooled) >= 0.90
    return dict(control=control, pairs=len(rows), completed=total, candidate_ns=sum(candidates) / total,
                reference_ns=sum(references) / total, median=median, pooled=pooled,
                p10=percentile(ratios, .1), p90=percentile(ratios, .9), passed=passed)


def summarize(rows, required, cores, rounds):
    groups = {}
    for row in rows:
        key = row["kind"], row["model"], row["workload"]
        groups.setdefault(key, []).append(row)
    if set(groups) != required or not required:
        raise ValueError(f"Missing or unexpected workloads: {sorted(set(groups) ^ required)}")
    summary = []
    for (kind, model, workload), records in sorted(groups.items()):
        controls = ["reference"]
        if kind in ("cases", "many", "small", "observed"):
            controls.append("standalone")
        for control in controls:
            try:
                result = statistics_for(records, cores, rounds, control)
            except ValueError as error:
                # ValueError identifies a missing pair, invalid timing or inconsistent output.
                raise ValueError(f"{model} {workload} {control}: {error}") from error
            summary.append(dict(kind=kind, model=model, workload=workload, **result))
    return summary


def read_csv(path):
    with path.open("r", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    """Stream the samples so failed experiments retain their partial evidence."""
    writer = None
    with path.open("w", encoding="utf-8", newline="") as stream:
        for row in rows:
            if writer is None:
                writer = csv.DictWriter(stream, fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
            stream.flush()
    if writer is None:
        raise ValueError(f"No records for {path.name}")


def _positive(record, fields):
    if any(int(record.get(field, 0)) < 1 for field in fields):
        raise ValueError(f"Missing positive measurement in {fields}")


def validate_startup(sample):
    """Require both process launches, a real cold build and a closed disk hit."""
    first, hit = sample["miss"], sample["disk"]
    _positive(sample, ("direct_ns", "executable_ns"))
    _positive(first, ("configure_ns", "build_ns"))
    if first["cache"] != "miss" or not first["spawned"] or not sample["rule"]:
        raise ValueError("Missing cold build evidence")
    if hit["cache"] != "disk" or hit["spawned"] or hit["configure_ns"] or hit["build_ns"]:
        raise ValueError("Cache hit launched a build or a subprocess")
    for field in ("sha256", "compiler_id", "version"):
        if not first[field] or first[field] != hit[field]:
            raise ValueError(f"Disk hit changed {field}")
    for record in (first, hit):
        _positive(record, ("total_ns", "process_ns", "create_ns", "reuse_ns", "parse_ns", "prepare_ns",
                           "first_tick_ns", "load_ns", "render_ns"))
        if record["total_ns"] >= record["process_ns"]:
            raise ValueError("Inconsistent startup and process timing")


def check_work(row, steps):
    """Reconstruct the exact count from the workload, independently of the timer."""
    kind = row["kind"]
    prefix = 0
    repeat = 1
    if kind == "build":
        ticks = 1
        _positive(row, ("parse_ns", "render_ns", "prepare_ns", "load_ns", "total_ns",
                        "create_ns", "first_tick_ns", "reuse_ns", "executable_ns"))
    elif kind == "observed":
        ticks, prefix = 256 * 18, 256 * 2
        if row["workload"] == "256x16-step-trace-repeated":
            repeat = math.ceil(steps / (ticks - prefix))
    elif kind in ("binding", "many"):
        ticks = steps
    else:
        count, length = int(row["cases"]), int(row["length"])
        if f"{count}x{length or 'mix'}" != row["workload"]:
            raise ValueError("Invalid batch label")
        prefix = 2 * count
        segment = sum(case_lengths(count, length, int(row.get("pair", 0))))
        target = min(steps, 8192) if kind == "small" else steps
        repeat = max(1, math.ceil(target / max(1, segment)))
        ticks = segment + prefix
    if (int(row["ticks"]), int(row.get("prefix_ticks", 0)), int(row["repeat"])) != (ticks, prefix, repeat):
        raise ValueError("Incorrect measured workload or prefix length")


def _long_summary(rows, name, control, completed):
    candidates = [int(r["candidate_ns"]) for r in rows]
    references = [int(r[control + "_ns"]) for r in rows]
    ratios = [a / b for a, b in zip(references, candidates)]
    median = statistics.median(ratios)
    pooled = sum(references) / sum(candidates)
    return dict(kind="stress", model=MODELS[0], workload=name, control=control, pairs=len(rows),
                completed=completed, candidate_ns=sum(candidates) / completed,
                reference_ns=sum(references) / completed, median=median, pooled=pooled,
                p10=percentile(ratios, .1), p90=percentile(ratios, .9), passed=min(median, pooled) >= .90)


def stress(windows, cases, count=1024, size=1 << 20, target=1000000):
    """Reject gaps, truncated runs, wrong totals and inconsistent result tables."""
    if len(windows) != count or len(cases) != math.ceil(target / 4096):
        raise ValueError("Incomplete stress evidence")
    for rows in (windows, cases):
        for row in rows:
            _positive(row, ("rss", "handles", "candidate_ns", "reference_ns"))
            if len(row["digest"]) != 64 or row["digest"] != row["reference_digest"]:
                raise ValueError("Invalid long-run result")
    for index, row in enumerate(windows):
        if int(row["window"]) != index or int(row["committed"]) != (index + 1) * size:
            raise ValueError("Discontinuous feedback sequence")
    for index, row in enumerate(cases):
        first = index * 4096
        length = min(4096, target - first)
        _positive(row, ("verify_ns", "pack_ns", "standalone_ns"))
        if (int(row["first"]) != first or int(row["cases"]) != length or
                int(row["prefix_ticks"]) != 2 * length or int(row["committed"]) != 130 * length):
            raise ValueError("Incomplete case batch")
    return [_long_summary(windows, "windows", "reference", count * size),
            _long_summary(cases, "million", "reference", target * 130),
            _long_summary(cases, "million", "standalone", target * 130)]


def inspect(directory):
    meta = json.loads((directory / "environment.json").read_text("utf-8"))
    profile, cores = meta["profile"], meta["cores"]
    workers, rounds, steps = PROFILES[profile]
    if (meta["rounds"] != rounds or meta["steps"] != steps or tuple(meta["models"]) != MODELS
            or (profile != "smoke" and not meta["installed"])):
        raise ValueError("Measurement profile or installation mismatch")
    if len(cores) != workers or len(set(cores)) != workers:
        raise ValueError(f"Expected {workers} different cores")
    rows = []
    for core in cores:
        for category in (["feedback", "replay", "observed", "build"] if profile == "release" else ["feedback", "replay"]):
            data = read_csv(directory / f"{category}-{core}.csv")
            for row in data:
                if int(row["core"]) != core:
                    raise ValueError("Incorrect core assignment")
                check_work(row, steps)
            rows.extend(data)
    summary = summarize(rows, expected(profile), cores, rounds)
    if profile == "release":
        for core in cores:
            for compiler in COMPILERS:
                path = directory / f"startup-{compiler}-{core}.json"
                validate_startup(json.loads(path.read_text("utf-8")))
        summary.extend(stress(read_csv(directory / "windows.csv"), read_csv(directory / "million.csv")))
    write_csv(directory / "summary.csv", summary)
    failures = []
    for row in summary:
        gated = row["kind"] in ("binding", "many", "cases", "build", "stress") and profile == "release"
        if gated and not row["passed"]:
            failures.append(row)
        print(f"{row['model']} {row['workload']} {row['control']}  "
              f"median={row['median']:.2%} pooled={row['pooled']:.2%} "
              f"p10={row['p10']:.2%} p90={row['p90']:.2%}")
    if failures:
        raise SystemExit(f"Below target: {failures}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.check:
        self_check()
        print("Simulation benchmark validation self-check passed")
    if args.input:
        inspect(args.input)
    elif not args.check:
        parser.error("Use --check or --input DIRECTORY")


if __name__ == "__main__":
    main()
