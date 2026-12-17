"""Validate one immutable pair of distributions before and after the release upload."""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def distributions(directory, tag):
    """Accept exactly the pair for the resolved tag after matrix verification."""
    version = tag[1:]
    main, native = "pyfcstm-" + version, "pyfcstm_native-" + version
    required = {main + ".tar.gz", main + "-py3-none-any.whl", native + ".tar.gz"}
    files = {path.name: path for path in directory.iterdir()}
    wheels = files.keys() - required
    if not required <= files.keys() or not wheels or not all(
        re.fullmatch(re.escape(native) + r"-cp\d+-cp\d+m?-[\w.]+\.whl", name) for name in wheels
    ):
        raise ValueError(f"Unexpected PyPI files for {tag}: {sorted(files)}")
    projects = {"pyfcstm": {}, "pyfcstm-native": {}}
    for name, path in sorted(files.items()):
        project = "pyfcstm-native" if name.startswith(native) else "pyfcstm"
        projects[project][name] = _hash(path)
    print(f"{tag}: {len(files)} distributions for one PyPI upload")
    return projects


def _missing(expected, existing):
    for name, digest in existing.items():
        if name not in expected or expected[name] != digest:
            raise ValueError(f"Unexpected or conflicting file {name}. Retry with the original artifacts.")
    return sorted(expected.keys() - existing.keys())


def draft_assets(assets, draft, pending=None):
    """Stage only missing links, or verify the complete draft before making it public."""
    if not draft["isDraft"]:
        raise ValueError("Refusing to edit a public release")
    expected = {path.name: "sha256:" + _hash(path) for path in assets.iterdir()}
    missing = _missing(expected, {item["name"]: item["digest"] for item in draft["assets"]})
    if pending is None:
        if missing:
            raise ValueError(f"Incomplete GitHub release: {missing}")
        return
    pending.mkdir()
    for name in missing:
        os.link(assets / name, pending / name)
    print(f"GitHub draft needs {len(missing)} of {len(expected)} files")


def published(project, version):
    """Read the public index. Only an absent release permits a first upload."""
    try:
        with urlopen(f"https://pypi.org/pypi/{project}/{version}/json", timeout=30) as response:
            items = json.load(response)["urls"]
    except HTTPError as error:
        # HTTPError: PyPI returns 404 for a new project or an unpublished version.
        error.close()
        if error.code == 404:
            return {}
        raise
    if any(item.get("yanked", False) for item in items):
        raise ValueError(f"Refusing to resume a yanked release of {project}")
    return {item["filename"]: item["digests"]["sha256"] for item in items}


def registry(projects, version, confirm):
    """Fail on conflicting bytes and allow the public index time to catch up."""
    for attempt in range(7):
        missing = []
        for project, expected in projects.items():
            missing.extend(_missing(expected, published(project, version)))
        if not confirm or not missing:
            print(f"PyPI needs {len(missing)} files")
            return
        if attempt < 6:
            time.sleep(20)
    raise ValueError(f"PyPI is missing {missing}. Re-run failed jobs with the original artifacts.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "preflight", "draft", "confirm"))
    parser.add_argument("tag")
    parser.add_argument("--dist", type=Path, default=Path("pypi-dist"))
    parser.add_argument("--assets", type=Path, default=Path("release-assets"))
    parser.add_argument("--pending", type=Path, default=Path("draft-pending"))
    args = parser.parse_args(argv)
    projects = distributions(args.dist, args.tag)
    if args.command in ("draft", "confirm"):
        draft_assets(args.assets, json.load(sys.stdin), args.pending if args.command == "draft" else None)
    if args.command in ("preflight", "confirm"):
        registry(projects, args.tag[1:], args.command == "confirm")


if __name__ == "__main__":
    main()
