"""
Built-in template asset management for :mod:`pyfcstm`.

This module provides the runtime-facing API for packaged built-in templates.
The repository keeps editable template sources under the top-level
``templates/`` directory, while packaged distributions ship zipped template
assets under :mod:`pyfcstm.template` together with an ``index.json`` metadata
file.

The functions in this module intentionally do only three things:

* list the built-in template names available in the installed package
* return metadata for one packaged template
* extract one packaged template into a normal directory so the existing
  :class:`pyfcstm.render.StateMachineCodeRenderer` can consume it

This separation keeps built-in template distribution independent from the
renderer itself. The module does not parse DSL code, does not render output
files directly, and does not implement any template-specific business logic.

The module contains the following public components:

* :func:`list_templates` - Return the names of packaged built-in templates
* :func:`has_template` - Check whether one built-in template is available
* :func:`get_template_info` - Return metadata for one packaged template
* :func:`extract_template` - Extract one packaged template into a directory

Example::

    >>> from pyfcstm.template import list_templates, extract_template
    >>> isinstance(list_templates(), list)
    True

.. note::
   The packaged template assets are generated from repository-root template
   sources during the template packaging step. This module only reads the
   packaged results already present inside :mod:`pyfcstm`.
"""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List

__all__ = [
    'list_templates',
    'has_template',
    'get_template_info',
    'extract_template',
]


def _source_links(directory):
    """Map shared files and component directories to like-named paths in a sibling."""
    root = Path(directory)
    manifest = root.parent / 'pyfcstm-links.json'
    project = os.path.normcase(root.name)
    if not manifest.is_file():
        # Before the manifest, the packager knew exactly two C++ wrapper pairs.
        peer = {'cpp': 'c', 'cpp_poll': 'c_poll'}.get(project)
        if not peer:
            return {}
        return {name: root.parent / peer / name for name in ('machine.c.j2', 'machine.h.j2')}
    if not (root / 'template.json').is_file():
        return {}
    try:
        projects = json.loads(manifest.read_text(encoding='utf-8'))
    except json.JSONDecodeError as error:
        # json.loads cannot identify the file that supplied malformed JSON.
        raise ValueError('Invalid {}: {}'.format(manifest, error)) from error
    if not isinstance(projects, dict):
        raise ValueError('{} must map template names to links'.format(manifest))
    entries = next((links for name, links in projects.items() if os.path.normcase(name) == project), {})
    if not isinstance(entries, dict):
        raise ValueError('{} must contain a link map for {}'.format(manifest, root.name))
    links = {}
    for name, peer in entries.items():
        path = Path(name)
        folder = name.endswith('/')
        if (
            path.anchor or '..' in path.parts
            or (not folder and path.suffix != '.j2')
            or (folder and (len(path.parts) < 2 or not all(p.isidentifier() for p in path.parts)))
            or path.as_posix() + ('/' if folder else '') != name or not isinstance(peer, str)
            or not peer.isidentifier() or os.path.normcase(peer) == project
        ):
            raise ValueError('Invalid template link {!r} to {!r}'.format(name, peer))
        links[name] = root.parent / peer / path
    return links


def _checkout_stubs(directory, entries=None):
    """Resolve Git text stubs, leaving symlinks and local copies untouched."""
    root = Path(directory)
    if entries is None:
        entries = _source_links(root)
    links = {}
    for name, target in entries.items():
        path = root / name
        if path.is_symlink() or not path.is_file():
            continue
        stub = Path(os.path.relpath(target, path.parent)).as_posix().encode('utf-8')
        if path.stat().st_size > len(stub) + 2:
            continue
        if path.read_bytes().rstrip(b'\r\n').replace(b'\\', b'/') == stub:
            links[name] = target
    if links and not (root.parent / 'pyfcstm-links.json').is_file():
        # Only recognize the intact legacy pair. A single path can be literal text.
        wrapper = ('template.json', 'machine.cpp.j2', 'machine.hpp.j2')
        if links != entries or not all((root / name).is_file() for name in wrapper):
            return {}
        core = next(iter(links.values())).parent
        if not (core / 'template.json').is_file() or not all(target.is_file() for target in links.values()):
            return {}
    return links


def _checkout_links(directory):
    """Expand a checked-out directory stub into its named Jinja components."""
    links = {}
    for name, target in _checkout_stubs(directory).items():
        if name.endswith('/'):
            for component in _library_members(target):
                links[name + component.name] = component
        else:
            links[name] = target
    return links


def _library_members(folder):
    """A shared directory contains only ordinary, sibling Jinja files."""
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('Missing component directory {}'.format(folder))
    for member in sorted(folder.iterdir()):
        if member.is_symlink() or not member.is_file() or member.suffix != '.j2':
            raise ValueError('Invalid shared component {}'.format(member))
        yield member


def _module_dir() -> str:
    """
    Return the absolute directory path of this module.

    :return: Absolute directory path containing packaged template assets.
    :rtype: str
    """
    return os.path.dirname(os.path.abspath(__file__))


def _index_path() -> str:
    """
    Return the absolute path to the packaged template index file.

    :return: Absolute path of ``index.json`` inside this module directory.
    :rtype: str
    """
    return os.path.join(_module_dir(), 'index.json')


def _load_index() -> Dict[str, List[Dict[str, object]]]:
    """
    Load the packaged template index metadata from disk.

    :return: Decoded JSON object from ``index.json``.
    :rtype: Dict[str, List[Dict[str, object]]]
    :raises FileNotFoundError: If the packaged template index is missing.
    :raises json.JSONDecodeError: If the packaged template index is invalid JSON.
    """
    with open(_index_path(), 'r', encoding='utf-8') as f:
        return json.load(f)


def _repo_template_source_dir(name: str) -> str:
    """
    Return the editable repository template source directory for ``name``.

    This helper is used as a development-checkout fallback when packaged zip
    assets are not present next to :mod:`pyfcstm.template`.

    :param name: Built-in template name.
    :type name: str
    :return: Absolute path to the repository template source directory.
    :rtype: str
    """
    repo_root = os.path.abspath(os.path.join(_module_dir(), '..', '..'))
    return os.path.join(repo_root, 'templates', name)


def list_templates() -> List[str]:
    """
    Return the names of packaged built-in templates.

    The names are read from the packaged ``index.json`` file and returned in
    the stored order. The result is suitable for CLI validation, documentation
    display, or built-in template discovery.

    :return: Built-in template names available in the installed package.
    :rtype: List[str]
    :raises FileNotFoundError: If the packaged template index is missing.
    :raises json.JSONDecodeError: If the packaged template index is invalid JSON.

    Example::

        >>> from pyfcstm.template import list_templates
        >>> templates = list_templates()
        >>> isinstance(templates, list)
        True
    """
    return [item['name'] for item in _load_index().get('templates', [])]


def has_template(name: str) -> bool:
    """
    Check whether a packaged built-in template exists.

    :param name: Built-in template name to check.
    :type name: str
    :return: ``True`` if the template exists, ``False`` otherwise.
    :rtype: bool
    :raises FileNotFoundError: If the packaged template index is missing.
    :raises json.JSONDecodeError: If the packaged template index is invalid JSON.

    Example::

        >>> from pyfcstm.template import has_template
        >>> has_template('python') in (True, False)
        True
    """
    return any(item == name for item in list_templates())


def get_template_info(name: str) -> Dict[str, object]:
    """
    Return metadata for one packaged built-in template.

    The returned dictionary is a shallow copy of the metadata entry stored in
    ``index.json``. Callers may modify the returned mapping without affecting
    the packaged metadata loaded by subsequent calls.

    :param name: Built-in template name.
    :type name: str
    :return: Metadata dictionary for the requested built-in template.
    :rtype: Dict[str, object]
    :raises LookupError: If the named template does not exist.
    :raises FileNotFoundError: If the packaged template index is missing.
    :raises json.JSONDecodeError: If the packaged template index is invalid JSON.

    Example::

        >>> from pyfcstm.template import get_template_info
        >>> info = get_template_info('python')  # doctest: +SKIP
        >>> info['name']  # doctest: +SKIP
        'python'
    """
    for item in _load_index().get('templates', []):
        if item['name'] == name:
            return dict(item)
    raise LookupError('Built-in template {name!r} not found.'.format(name=name))


def extract_template(name: str, output_dir: str) -> str:
    """
    Extract a packaged built-in template into ``output_dir``.

    This function normally unpacks the zip archive referenced by the template
    metadata entry and returns the extracted template directory path. In a
    development repository checkout, the packaged zip asset may be absent
    while the editable source template still exists under the repository-root
    ``templates/`` directory. In that case, the source template directory is
    copied into ``output_dir`` instead.

    The extracted or copied directory is intended to be passed directly to
    :class:`pyfcstm.render.StateMachineCodeRenderer`.

    :param name: Built-in template name.
    :type name: str
    :param output_dir: Target directory for extraction.
    :type output_dir: str
    :return: Extracted template directory path.
    :rtype: str
    :raises LookupError: If the template does not exist.
    :raises FileNotFoundError: If neither the packaged archive nor a
        development source template directory can be found, or if the
        extracted root directory is not present after unpacking.
    :raises zipfile.BadZipFile: If the packaged archive is not a valid zip file.

    Example::

        >>> from tempfile import TemporaryDirectory
        >>> from pyfcstm.template import extract_template
        >>> with TemporaryDirectory() as td:
        ...     path = extract_template('python', td)  # doctest: +SKIP
        ...     isinstance(path, str)  # doctest: +SKIP
        True
    """
    info = get_template_info(name)
    archive_path = os.path.join(_module_dir(), info['archive'])
    os.makedirs(output_dir, exist_ok=True)
    template_dir = os.path.join(output_dir, info.get('root_dir', name))
    if os.path.isfile(archive_path):
        with zipfile.ZipFile(archive_path, 'r') as zf:
            zf.extractall(output_dir)
    else:
        source_template_dir = _repo_template_source_dir(name)
        if not os.path.isdir(source_template_dir):
            raise FileNotFoundError(
                'Built-in template archive {archive!r} not found and source template directory '
                '{source!r} is also missing for {name!r}.'.format(
                    archive=archive_path,
                    source=source_template_dir,
                    name=name,
                )
            )
        links = _checkout_stubs(source_template_dir)

        def copy_source(source, dest):
            relative = Path(source).relative_to(source_template_dir).as_posix()
            if relative + '/' in links:
                os.mkdir(dest)
                for component in _library_members(links[relative + '/']):
                    shutil.copy2(component, dest)
                return dest
            return shutil.copy2(links.get(relative, source), dest)

        shutil.copytree(source_template_dir, template_dir, copy_function=copy_source)

    if not os.path.isdir(template_dir):
        raise FileNotFoundError(
            'Extracted template directory {path!r} not found after unpacking {name!r}.'.format(
                path=template_dir,
                name=name,
            )
        )
    return os.path.abspath(template_dir)
