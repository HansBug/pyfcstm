"""Check the shared release pipeline and exercise deliberate instances of drift."""

import argparse
from pathlib import Path
import copy
import sys

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
CREDENTIALS = {
    "PYPI_PASSWORD": "${{ secrets.PYPI_PASSWORD }}",
}
TARGET = "${{ needs.resolve_release_target.outputs.full_commit }}"
PIPELINE = "./.github/workflows/release_pipeline.yml"
MODE_LEAKS = ("github.event", "github.ref", "github.sha", "GITHUB_REF", "GITHUB_SHA")


def load(name):
    with open(WORKFLOWS / name, encoding="utf-8") as stream:
        return yaml.safe_load(stream)


def dump(value):
    return yaml.safe_dump(value, sort_keys=True)


def check_entry(name, workflow, publish):
    problems = []
    jobs = workflow["jobs"]
    callers = [key for key, job in jobs.items() if "uses" in job]
    others = [key for key in jobs if key not in callers]
    if len(callers) != 1 or len(others) != 1:
        return [
            "{}: expected one job that names the release and one that calls the pipeline, got {}".format(
                name, sorted(jobs)
            )
        ]
    caller, resolver = jobs[callers[0]], jobs[others[0]]
    if (caller.get("secrets") or {}) != (CREDENTIALS if publish else {}):
        problems.append(f"{name}: publishing credentials must be isolated from rehearsal")
    if caller["uses"] != PIPELINE:
        problems.append("{}: calls {} instead of {}".format(name, caller["uses"], PIPELINE))
    arguments = caller.get("with") or {}
    if set(arguments) != {"tag", "commit", "publish"} or arguments.get("publish") is not publish:
        problems.append("{}: must pass only tag, commit and publish: {}".format(name, publish))
    if set(resolver.get("outputs") or {}) != {"tag", "commit"}:
        problems.append("{}: job {} must output only tag and commit".format(name, others[0]))
    for step in resolver.get("steps") or []:
        if "uses" in step and not step["uses"].startswith("actions/checkout@"):
            problems.append(
                "{}: job {} may only check out and compute names, not use {}".format(name, others[0], step["uses"])
            )
        for word in ("make ", "pip ", "gh ", "upload", "publish"):
            if word in step.get("run", ""):
                problems.append(
                    "{}: job {} runs {!r}; release work belongs in the pipeline".format(name, others[0], word.strip())
                )
    return problems


def check_pipeline(pipeline, text):
    problems = []
    triggers = pipeline.get(True, pipeline.get("on"))
    if set(triggers) != {"workflow_call"}:
        problems.append("release_pipeline.yml: must only be callable, not triggered: {}".format(sorted(triggers)))
    if set(triggers["workflow_call"].get("secrets") or {}) != set(CREDENTIALS):
        problems.append("release_pipeline.yml: unexpected publishing credentials")
    if "native_wheels" not in pipeline["jobs"]["release_gate"].get("needs", []):
        problems.append("release_pipeline.yml: driver wheels must pass the release gate")
    native = pipeline["jobs"]["native_wheels"]
    builds = [step["run"] for step in native["steps"] if "tools/build_compiled_wheels.py" in step.get("run", "")]
    if (native["strategy"]["matrix"] != "${{ fromJSON(needs.resolve_release_target.outputs.native_matrix) }}"
            or len(builds) != 1 or "--host-only" in builds[0]
            or any(flag not in builds[0] for flag in ("--target", "--source", "--model", "--identity", "--test-report"))):
        problems.append("release_pipeline.yml: require the complete cibuildwheel matrix from the staged sdist")
    for leak in MODE_LEAKS:
        if leak in text:
            problems.append(
                "release_pipeline.yml: refers to {}; release and rehearsal may only differ through inputs.publish".format(
                    leak
                )
            )
    publish_steps, rehearsal_steps = [], []
    for job_name, job in pipeline["jobs"].items():
        if "inputs.publish" in dump({key: value for key, value in job.items() if key != "steps"}):
            problems.append("release_pipeline.yml: job {} depends on inputs.publish".format(job_name))
        steps = job.get("steps") or []
        if any("make build_info" in step.get("run", "") for step in steps):
            expected = {
                "PYFCSTM_BUILD_COMMIT": TARGET,
                "PYFCSTM_BUILD_DIRTY": "false",
                "PYFCSTM_BUILD_REF": "${{ needs.resolve_release_target.outputs.tag }}",
            }
            if any(job.get("env", {}).get(key) != value for key, value in expected.items()):
                problems.append(f"{job_name} builds without the exact release identity")
            if not any(
                step.get("uses", "").startswith("actions/checkout@") and step.get("with", {}).get("ref") == TARGET
                for step in steps
            ):
                problems.append(f"{job_name} must check out the resolved commit")
        conditional_seen = False
        for step in job.get("steps") or []:
            condition = str(step.get("if", ""))
            if "inputs.publish" in dump({key: value for key, value in step.items() if key != "if"}):
                problems.append(
                    "release_pipeline.yml: step {!r} uses inputs.publish outside its condition".format(
                        step.get("name")
                    )
                )
            if (
                "pypa/gh-action-pypi-publish@" in step.get("uses", "") or "gh release " in step.get("run", "")
            ) and condition.replace(" ", "") != "${{inputs.publish}}":
                problems.append("release_pipeline.yml: unguarded publication")
            if "inputs.publish" not in condition:
                if conditional_seen:
                    problems.append(
                        "release_pipeline.yml: shared step {!r} runs after a publishing step".format(step.get("name"))
                    )
                continue
            conditional_seen = True
            if job_name != "publish_release":
                problems.append(
                    "release_pipeline.yml: step {!r} of job {} depends on inputs.publish".format(
                        step.get("name"), job_name
                    )
                )
            normalized = condition.replace(" ", "")
            if normalized == "${{inputs.publish}}":
                publish_steps.append(step)
            elif normalized == "${{!inputs.publish}}":
                rehearsal_steps.append(step)
            else:
                problems.append(
                    "release_pipeline.yml: step {!r} has condition {!r}".format(step.get("name"), condition)
                )
    if len(publish_steps) != 3:
        problems.append("release_pipeline.yml: expected 3 publishing steps, got {}".format(len(publish_steps)))
    elif "gh release upload" not in publish_steps[0].get("run", "") or "gh release edit" not in publish_steps[-1].get(
        "run", ""
    ):
        problems.append("release_pipeline.yml: draft must precede PyPI and become public last")
    packages = [step.get("with") for step in publish_steps if "uses" in step]
    if packages != [{"password": CREDENTIALS["PYPI_PASSWORD"], "packages-dir": "pypi-dist", "skip-existing": True}]:
        problems.append("release_pipeline.yml: both packages must use one retryable PyPI upload")
    check = 'python3 -I tools/release_distributions.py '
    steps = pipeline["jobs"]["publish_release"]["steps"]
    staged = [step for step in steps if check + 'check "$TARGET_TAG"' in step.get("run", "")]
    if len(staged) != 1 or staged[0]["run"].count("pypi / ") != 2 or "if" in staged[0]:
        problems.append("release_pipeline.yml: verify both projects in one directory during rehearsal")
    if len(publish_steps) == 3:
        if publish_steps[0].get("env", {}).get("HAS_PYPI_TOKEN") != "${{ secrets.PYPI_PASSWORD != '' }}":
            problems.append("release_pipeline.yml: require the shared publishing credential before staging")
        draft = publish_steps[0].get("run", "")
        public = publish_steps[-1].get("run", "")
        for script, commands in ((draft, ('test "$HAS_PYPI_TOKEN" = true', check + "preflight", check + "draft",
                                         "gh release upload")), (public, (check + "confirm", "gh release edit"))):
            positions = [script.find(item) for item in commands]
            if -1 in positions or positions != sorted(positions) or "--clobber" in script:
                problems.append("release_pipeline.yml: missing or misordered publication checks")
    for step in publish_steps:
        if "uses" in step:
            if not step["uses"].startswith("pypa/gh-action-pypi-publish@"):
                problems.append("release_pipeline.yml: only the PyPI action may publish packages")
            continue
        for line in step.get("run", "").splitlines():
            line = line.strip()
            if line and not line.startswith(
                (
                    "set -euo pipefail",
                    'test "$HAS_PYPI_TOKEN" = true',
                    check + 'preflight "$TARGET_TAG"',
                    "if compgen -G 'draft-pending/*' > /dev/null; then gh release upload ",
                    "gh release ",
                    'test "$(gh release ',
                )
            ):
                problems.append(
                    "release_pipeline.yml: publishing step {!r} runs {!r}; only guarded release commands may differ".format(
                        step.get("name"), line
                    )
                )
    if not any(
        "gh release upload" in step.get("run", "") and "draft-pending/*" in step.get("run", "")
        for step in publish_steps
    ):
        problems.append("release_pipeline.yml: expected a checked draft upload")
    if len(rehearsal_steps) != 1:
        problems.append("release_pipeline.yml: expected 1 rehearsal step, got {}".format(len(rehearsal_steps)))
    for step in rehearsal_steps:
        if (
            not step.get("uses", "").startswith("actions/upload-artifact@")
            or (step.get("with") or {}).get("path") != "release-assets/*"
        ):
            problems.append("release_pipeline.yml: the rehearsal step must upload release-assets/* as an artifact")
    return problems


def find_problems(release, release_test, pipeline, pipeline_text):
    return (
        check_entry("release.yml", release, True)
        + check_entry("release_test.yml", release_test, False)
        + check_pipeline(pipeline, pipeline_text)
    )


def self_check(release, release_test, pipeline, text):
    assert find_problems(release, release_test, pipeline, text) == [], find_problems(
        release, release_test, pipeline, text
    )

    def expect(
        fragment,
        release=release,
        release_test=release_test,
        pipeline=pipeline,
        text=text,
    ):
        found = find_problems(release, release_test, pipeline, text)
        assert any(fragment in item for item in found), (fragment, found)

    mutated = copy.deepcopy(release_test)
    mutated["jobs"]["extra"] = {"runs-on": "ubuntu-22.04", "steps": [{"run": "true"}]}
    expect("release_test.yml: expected one job", release_test=mutated)
    mutated = copy.deepcopy(release_test)
    next(job for job in mutated["jobs"].values() if "uses" in job)["with"]["publish"] = True
    expect("release_test.yml: must pass only", release_test=mutated)
    mutated = copy.deepcopy(release)
    next(job for job in mutated["jobs"].values() if "uses" not in job)["steps"].append({"run": "make package"})
    expect("release.yml: job", release=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["package_stage"]["steps"][0]["if"] = "${{ inputs.publish }}"
    expect("of job package_stage depends on inputs.publish", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["publish_release"]["steps"] = [
        s for s in mutated["jobs"]["publish_release"]["steps"] if "!inputs.publish" not in str(s.get("if", ""))
    ]
    expect("expected 1 rehearsal step", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    step = next(s for s in mutated["jobs"]["publish_release"]["steps"] if "gh release upload" in s.get("run", ""))
    step["run"] += "\nmake package\n"
    expect("only guarded release commands may differ", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["publish_release"]["steps"].append({"name": "late", "run": "true"})
    expect("runs after a publishing step", pipeline=mutated)
    mutated = copy.deepcopy(release_test)
    mutated["jobs"]["pipeline"]["secrets"] = CREDENTIALS
    expect("isolated from rehearsal", release_test=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["package_stage"]["env"] = {}
    expect("builds without", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["package_stage"]["steps"][0]["with"]["ref"] = "main"
    expect("check out the resolved commit", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["release_gate"]["needs"].remove("native_wheels")
    expect("driver wheels", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    mutated["jobs"]["native_wheels"]["strategy"]["matrix"] = {"os": ["ubuntu-22.04"]}
    expect("complete cibuildwheel", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    step = next(s for s in mutated["jobs"]["native_wheels"]["steps"]
                if "tools/build_compiled_wheels.py" in s.get("run", ""))
    original = step["run"]
    step["run"] = original.replace("--test-report", "--omit-report")
    expect("complete cibuildwheel", pipeline=mutated)
    step["run"] = original + " --host-only"
    expect("complete cibuildwheel", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    uploads = [
        step
        for step in mutated["jobs"]["publish_release"]["steps"]
        if "pypa/gh-action-pypi-publish@" in step.get("uses", "")
    ]
    uploads[0]["with"]["packages-dir"] = "other"
    expect("one retryable", pipeline=mutated)
    del uploads[0]["if"]
    expect("unguarded publication", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    step = next(s for s in mutated["jobs"]["publish_release"]["steps"] if "gh release upload" in s.get("run", ""))
    del step["env"]["HAS_PYPI_TOKEN"]
    expect("shared publishing credential", pipeline=mutated)
    step["run"] = "gh release edit"
    expect("checked draft upload", pipeline=mutated)
    for old in ("preflight", "confirm", "draft", "check"):
        mutated = copy.deepcopy(pipeline)
        for step in mutated["jobs"]["publish_release"]["steps"]:
            if "run" in step:
                step["run"] = step["run"].replace("release_distributions.py " + old, "release_distributions.py gone")
        expect("during rehearsal" if old == "check" else "misordered", pipeline=mutated)
    mutated = copy.deepcopy(pipeline)
    steps = mutated["jobs"]["publish_release"]["steps"]
    duplicate = next(step for step in steps if step.get("uses", "").startswith("pypa/gh-action-pypi-publish@"))
    steps.insert(-1, copy.deepcopy(duplicate))
    expect("expected 3 publishing", pipeline=mutated)
    expect("refers to github.event", text=text + "\n# ${{ github.event_name }}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    args = parser.parse_args()
    if not (args.check or args.self_check):
        parser.error("Specify --check or --self-check")
    release, release_test = load("release.yml"), load("release_test.yml")
    pipeline = load("release_pipeline.yml")
    with open(WORKFLOWS / "release_pipeline.yml", encoding="utf-8") as stream:
        text = stream.read()
    problems = find_problems(release, release_test, pipeline, text)
    for item in problems:
        print("ERROR:", item)
    if problems:
        sys.exit(1)
    if args.self_check:
        self_check(release, release_test, pipeline, text)
    print("Release and rehearsal use the same pipeline with separate publication steps")


if __name__ == "__main__":
    main()
