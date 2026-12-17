"""Content-validated local model libraries and one Ninja tree per toolchain."""

import hashlib
import json
import logging
import os
import re
import shutil
import sys
import sysconfig
from contextlib import nullcontext
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4
from weakref import WeakValueDictionary

from ._locks import exclusive, private
from ._render import ASSETS, _digest, render_model
from ._toolchain import BuiltLibrary, build_model, resolve
from .errors import CompiledSimulationBuildError

_LOG = logging.getLogger(__name__)

# Only living factories, packets, sessions and calls keep a DLL loaded.
_LOADED = WeakValueDictionary()
_ENVIRONMENT = frozenset({
    "PATH", "PATHEXT", "CC", "CFLAGS", "CPPFLAGS", "LDFLAGS", "LD", "AR",
    "CPATH", "C_INCLUDE_PATH", "LIBRARY_PATH", "COMPILER_PATH", "GCC_EXEC_PREFIX",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH",
    "INCLUDE", "LIB", "LIBPATH", "CL", "_CL_", "LINK", "SDKROOT", "DEVELOPER_DIR",
    "MACOSX_DEPLOYMENT_TARGET", "SOURCE_DATE_EPOCH", "VCTOOLSINSTALLDIR",
    "WINDOWSSDKDIR", "WINDOWSSDKVERSION", "UCRTVERSION", "UNIVERSALCRTSDKDIR",
})
_TOOLS = ("cc", "gcc", "clang", "cl", "clang-cl", "ld", "as", "link", "rc", "mt", "xcrun")
_SOURCES = ("model.c", "model_api.h", "machine.c", "machine.h", "stamp.h")


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@lru_cache(maxsize=1024)
def _tool_digest(path, identity):
    # The identity includes the inode and change timestamp. Do not apply
    # this process-local optimization to a model binary before loading it.
    return _hash(path)


def _identity(path):
    try:
        info = path.stat()
    except FileNotFoundError:
        # FileNotFoundError: a previous tool, include or SDK no longer exists.
        return None
    token = info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    return token, _tool_digest(path, token) if path.is_file() else None


def _request_key(request, spec):
    env = request.env
    names = _ENVIRONMENT | {name.upper() for name in spec.env}
    settings = sorted((key, value) for key, value in env.items() if
                      key.upper() in names or key.upper().startswith(("CMAKE_", "VSCMD_", "ZIG_")))
    search = env.get("PATH", os.defpath)
    paths = [shutil.which(tool, path=search) for tool in _TOOLS]
    return _digest((
        sys.implementation.cache_tag, sysconfig.get_platform(), sys.byteorder,
        str(request.cmake), str(request.ninja), request.args, settings, paths,
    ))


def _publish(path, data):
    """Only a fully written, checksummed object can replace the old index."""
    with TemporaryDirectory(dir=str(path.parent)) as staging:
        part = Path(staging) / "index.part"
        part.write_text(json.dumps({"sha256": _digest(data), "data": data}), encoding="utf-8")
        os.replace(str(part), str(path))


def _read(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        data = value["data"]
        if isinstance(data, dict) and value["sha256"] == _digest(data):
            return data
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        # Absent file, truncated JSON/UTF-8, missing keys or invalid container.
        # A cache miss is observable through BuildInfo and repairs the index.
        _LOG.debug("No valid compiled simulation index at %s", path)
        return {}
    return {}


def _dependency_paths(request, spec, build, built):
    """Use CMake's file API to include configuration inputs beyond the root file."""
    reply = build / ".cmake" / "api" / "v1" / "reply"
    project_file = next(reply.glob("cmakeFiles-v1-*.json"))
    tools_file = next(reply.glob("toolchains-v1-*.json"))
    launchers = build / "launchers.txt"
    project = json.loads(project_file.read_text(encoding="utf-8"))
    tools = json.loads(tools_file.read_text(encoding="utf-8"))
    paths = {built.compiler, request.cmake, request.ninja, Path(sys.executable),
             project_file, tools_file, launchers, build / "CMakeCache.txt",
             build / "build.ninja", build / "CMakeFiles" / "rules.ninja",
             build / "identity.txt", build / "model-path.txt",
             ASSETS / "probe" / "CMakeLists.txt", ASSETS / "probe" / "probe.c"}
    paths.update(Path(project["paths"]["source"]) / item["path"]
                 for item in project["inputs"] if not item.get("isGenerated"))
    for entry in tools["toolchains"]:
        implicit = entry["compiler"].get("implicit", {})
        for category in ("includeDirectories", "linkDirectories"):
            paths.update(Path(name) for name in implicit.get(category, ()))
    for name in ("SDKROOT", "VCToolsInstallDir", "WindowsSdkDir"):
        value = request.env.get(name, request.env.get(name.upper()))
        if value:
            paths.add(Path(value))
    tokens = spec.compile_options + spec.link_options
    if isinstance(spec.compiler, tuple):
        tokens += spec.compiler[1:]
    for line in launchers.read_text(encoding="utf-8").splitlines():
        if line:
            program, *args = line.split(";")
            paths.add(Path(shutil.which(program, path=request.env.get("PATH")) or program))
            tokens += tuple(args)
    paths.update(Path(arg).absolute() for arg in tokens if not arg.startswith("-") and Path(arg).is_file())
    return sorted(map(str, paths))


def _signature(paths):
    return _digest([(name, _identity(Path(name))) for name in paths])


def _configured(config, key):
    return (config.get("request") == key and config["reusable"] and
            config["signature"] == _signature(config["dependencies"]))


def _configuration(request, spec, folder, built, key, temporary):
    paths = _dependency_paths(request, spec, folder / "build", built)
    if temporary:
        # No generated build rules survive. Keep checking all external
        # inputs, including the compiler, package assets and toolchain.
        paths = [name for name in paths if folder not in Path(name).parents]
    # CMake tracks include() and CMAKE_CONFIGURE_DEPENDS. External commands
    # and undeclared file reads in a custom toolchain cannot be inferred.
    opaque = re.compile(r"(?im)^\s*(?:execute_process|file|try_run)\s*\(")
    # CMake expands Windows 8.3 paths even when the venv imports through a
    # short path. Only the bundled selector may run our known host probes.
    selector = ASSETS / "select.cmake"
    custom = [Path(name) for name in paths if name.endswith(".cmake") and
              "Modules" not in Path(name).parts and not Path(name).samefile(selector)]
    # Forced includes and response files can open more files than CMake
    # reports. Do not reuse a library based on the first header alone.
    indirect = re.compile(r"""(?:^|[\s"',;=])(?:-include|-imacros|/FI|@|--config\b)""")
    flags = " ".join((*spec.compile_options, *spec.link_options, built.compiler_args,
                      request.env.get("CL", ""), request.env.get("_CL_", "")))
    cache = (folder / "build" / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    reusable = not (indirect.search(flags) or indirect.search(cache) or
                    any(opaque.search(path.read_text(encoding="utf-8", errors="replace")) for path in custom))
    return dict(request=key, dependencies=paths, signature=_signature(paths),
                reusable=reusable, tool=[built.origin, str(built.compiler), built.compiler_args,
                                         built.compiler_id, built.version, built.target])


def _validated(entry, config, layout):
    record = _read(entry / "index.json")
    if record.get("build") != config["signature"] or record.get("model") != layout.key:
        return None
    name = record["file"]
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:dll|so|dylib)", name):
        return None
    path = entry / name
    if path.is_symlink() or not path.is_file() or _hash(path) != record["sha256"]:
        return None
    origin, compiler, args, kind, version, target = config["tool"]
    return BuiltLibrary(path, origin, Path(compiler), args, kind, version, target, 0.0, 0.0)


def _load_checked(built, layout, load):
    before = perf_counter()
    cached = _LOADED.get(built.path)
    if cached is not None:
        return cached, "memory", perf_counter() - before
    digest = _hash(built.path)
    library = load(built, layout)
    if _hash(built.path) != digest:
        raise CompiledSimulationBuildError("load", "Model library changed while loading")
    _LOADED[built.path] = library
    return library, "disk", perf_counter() - before


def _retire(entry, current):
    for previous in entry.iterdir():
        if previous != current and re.fullmatch(r"[0-9a-f]{32}\.(?:dll|so|dylib)", previous.name):
            try:
                previous.unlink()
            except PermissionError:
                # PermissionError: Windows keeps a live DLL locked. Retry on the next publication.
                _LOG.debug("Deferring removal of mapped model image %s", previous)


def _needs_short_workspace(folder):
    """Leave half of MAX_PATH for CMake's probe and compiler scratch paths.

    Windows counts UTF-16 code units. Even with long paths enabled for
    Python, cl.exe can reject the nested CMakeScratch/TryCompile sources.
    """
    return os.name == "nt" and len(str(folder).encode("utf-16-le", "surrogatepass")) > 2 * 128


def _compile(request, spec, key, folder, configured, staging):
    """Build in the cache or use a private short path for legacy Windows tools."""
    temporary = _needs_short_workspace(folder)
    with (TemporaryDirectory() if temporary else nullcontext(str(folder))) as name:
        work = Path(name)
        source = private(work / "src")
        build = work / "build"
        if not configured and build.exists():
            shutil.rmtree(str(build))
        transfer = shutil.copyfile if temporary else os.replace
        for filename in _SOURCES:
            transfer(str(staging / filename), str(source / filename))
        built = build_model(source, request, build)
        config = _configuration(request, spec, work, built, key, temporary)
        if temporary:
            # The cache can be on a different volume from TEMP. Keep the
            # atomic publication below entirely on the cache volume.
            local = staging / built.path.name
            shutil.copyfile(str(built.path), str(local))
            built = replace(built, path=local)
        return built, config


def _build(request, spec, key, folder, configured, staging, entry, layout, load):
    built, config = _compile(request, spec, key, folder, configured, staging)
    destination = entry / (uuid4().hex + built.path.suffix)
    os.replace(str(built.path), str(destination))
    built = replace(built, path=destination)
    library, _, elapsed = _load_checked(built, layout, load)
    _publish(folder / "configuration.json", config)
    _publish(entry / "index.json", dict(build=config["signature"], model=layout.key,
                                       file=destination.name, sha256=_hash(destination)))
    _retire(entry, destination)
    return built, library, "miss", elapsed


def _prepare(model, spec, root, load):
    request = resolve(spec)
    key = _request_key(request, spec)
    folder = private(private(root) / key[:24])
    with TemporaryDirectory(dir=str(folder)) as temp:
        start = perf_counter()
        staging = Path(temp)
        layout = render_model(model, staging)
        rendered = perf_counter() - start
        # One lock order for every model that can write this Ninja tree.
        with exclusive(folder):
            entry = private(folder / layout.key[:32])
            config = _read(folder / "configuration.json")
            configured = _configured(config, key)
            built = _validated(entry, config, layout) if configured else None
            if built is None:
                result = _build(request, spec, key, folder, configured, staging, entry, layout, load)
            else:
                result = (built, *_load_checked(built, layout, load))
    return layout, rendered, result


def prepare(model, spec, root, load):
    """Prepare and publish once, rechecking configuration after waiting."""
    try:
        return _prepare(model, spec, root, load)
    except OSError as error:
        # OSError: an inaccessible cache, tool file, SDK or failed filesystem operation.
        raise CompiledSimulationBuildError("cache", str(error)) from error
