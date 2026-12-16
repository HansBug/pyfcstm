"""Describe the native release jobs and validate their CPython wheel tags."""

import json
import re
from collections import Counter


def _target(os, arch, first, *, host=False, qemu="", msvc=""):
    return dict(os=os, arch=arch, first=first, host=host, qemu=qemu, msvc=msvc)


# 'host' also runs the full offline pyfcstm install matrix. Every wheel,
# including those on emulated architectures, must execute the driver test.
TARGETS = {
    "linux-x86_64": _target("ubuntu-22.04", "x86_64", 7, host=True),
    "linux-aarch64": _target("ubuntu-22.04-arm", "aarch64", 7, host=True),
    "linux-i686": _target("ubuntu-22.04", "i686", 7),
    "linux-armv7l": _target("ubuntu-22.04", "armv7l", 9, qemu="arm"),
    "linux-ppc64le": _target("ubuntu-22.04", "ppc64le", 9, qemu="ppc64le"),
    "linux-s390x": _target("ubuntu-22.04", "s390x", 9, qemu="s390x"),
    "linux-riscv64": _target("ubuntu-22.04", "riscv64", 9, qemu="riscv64"),
    "windows-x64": _target("windows-2022", "AMD64", 7, host=True, msvc="x64"),
    "windows-x86": _target("windows-2022", "x86", 7, msvc="x86"),
    "windows-arm64": _target("windows-11-arm", "ARM64", 9, msvc="arm64"),
    "macos-x86_64": _target("macos-15-intel", "x86_64", 7, host=True),
    "macos-arm64": _target("macos-15", "arm64", 8, host=True),
}


def identifiers(job, host_only=False):
    """Select conventional, GIL-enabled CPython ABIs explicitly."""
    target = TARGETS[job]
    arch = target["arch"]
    if job.startswith("linux-"):
        platforms = ["manylinux_" + arch]
        if not host_only:
            platforms.append("musllinux_" + arch)
    elif job.startswith("windows-"):
        platforms = [{"x86": "win32", "AMD64": "win_amd64", "ARM64": "win_arm64"}[arch]]
    else:
        platforms = ["macosx_" + arch]
    minors = [11] if host_only else range(target["first"], 15)
    return [f"cp3{minor}-{tag}" for tag in platforms for minor in minors]


def _platform_tag(name):
    """Only allow compatibility tags belonging to a single platform family."""
    if name.startswith("musllinux_"):
        return name.replace("musllinux_", "musllinux_1_2_")
    if name.startswith("macosx_"):
        return name.replace("macosx_", r"macosx_[0-9]+_[0-9]+_")
    if name.startswith("manylinux_"):
        arch = name.split("_", 1)[1]
        # auditwheel may add earlier compatible glibc policies on either
        # side of the requested baseline. Every alias must be for this CPU.
        baseline = {"armv7l": "31", "riscv64": "39"}.get(arch, "17")
        policy = f"manylinux_2_{baseline}_{arch}"
        if baseline == "17":
            policy = f"(?:{policy}|manylinux2014_{arch})"
        alias = fr"manylinux(?:1|2010|2014|_2_[0-9]+)_{arch}"
        return fr"(?:{alias}\.)*{policy}(?:\.{alias})*"
    return name


def contracted_patterns(job, host_only=False):
    """Return one filename suffix per required wheel, also used at publication."""
    patterns = []
    for identifier in identifiers(job, host_only):
        python, platform = identifier.split("-")
        abi = python + ("m" if python == "cp37" else "")
        patterns.append(fr"{python}-{abi}-{_platform_tag(platform)}\.whl")
    return patterns


def verify(job, version, wheels, tested, host_only=False):
    """Reject a skipped test even when the entire set of filenames is present."""
    prefix = re.escape(f"pyfcstm_native-{version}-")
    expected = contracted_patterns(job, host_only)
    names = [path.name for path in wheels]
    for name in names:
        matches = [pattern for pattern in expected if re.fullmatch(prefix + pattern, name)]
        if len(matches) != 1:
            raise ValueError(f"Unexpected or duplicate wheel for {job}: {name}")
        expected.remove(matches[0])
    if expected:
        raise ValueError(f"Missing wheels for {job}: {expected}")
    if Counter(names) != Counter(tested):
        raise ValueError(f"Wheel executions differ from artifacts for {job}: {names}, {tested}")


if __name__ == "__main__":
    # One source of truth for dispatch, each build and the checkout-free publisher.
    matrix = {"include": [dict(name=name, **target) for name, target in TARGETS.items()]}
    print("native_matrix=" + json.dumps(matrix, separators=(",", ":")))
    print("native_contracts=" + json.dumps({k: contracted_patterns(k) for k in TARGETS}, separators=(",", ":")))
