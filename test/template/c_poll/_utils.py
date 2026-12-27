import ctypes
import math
import os
import shutil
import subprocess
import textwrap
from contextlib import contextmanager
from tempfile import TemporaryDirectory

import pytest

from test.testings.template_options import configured_template
from test.template.native_role_utils import NativeRoleSupport
from test.template.native_role_utils import event_paths_in_id_order
from test.template.native_role_utils import namespace_action_groups

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.model.region import walk_namespaces
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.template import extract_template
from pyfcstm.utils import (
    to_c_identifier,
    to_c_path_identifier,
    to_c_public_identifier,
    to_c_public_macro_identifier,
)


class SimulationRuntimeExpressionError(ValueError, ArithmeticError):
    pass


class SimulationRuntimeDfsError(RuntimeError):
    pass


def _runtime_exception_from_message(message):
    if 'evaluation failed:' in message:
        cause_text = message.split('evaluation failed:', 1)[1].strip()
        if (
            'division by zero' in cause_text
            or 'modulo' in cause_text
            or 'negative power' in cause_text
        ):
            # The simulator raises ZeroDivisionError for all three: division by
            # zero, modulo by zero, and a zero base with a negative exponent.
            #
            # These are the interpreter's own wordings, and it has reworded them
            # three times across the supported range, so each arm matches the
            # part that is common to every version: `'negative power'` covers
            # both '0.0 cannot be raised to a negative power' and the shorter
            # 'zero to a negative power', and `'division by zero'` covers the
            # newest interpreters' unified modulo text.
            cause = ZeroDivisionError(cause_text)
        elif 'unsupported operand type' in cause_text:
            cause = TypeError(cause_text)
        elif (
            'negative shift count' in cause_text
            or 'math domain error' in cause_text
            or 'fractional power' in cause_text
            or 'cannot convert float NaN to integer' in cause_text
        ):
            # ValueError is what Python raises for a negative shift count, a
            # math function outside its domain, a power whose result would be
            # complex, and a NaN converted to an integer.
            cause = ValueError(cause_text)
        else:
            cause = ArithmeticError(cause_text)
        return SimulationRuntimeExpressionError(message), cause
    if (
        'structural stack-depth safety limit' in message
        or 'step safety limit' in message
        or 'safety limit' in message
        or 'suspected loop' in message
    ):
        # The simulator's search failures: a closed loop, or a safety limit on
        # the speculative steps, the stack depth or the nesting of group entries.
        return SimulationRuntimeDfsError(message), None
    if 'operation block writeback' in message:
        # A failed writeback is a runtime error of the cycle, reported without
        # a chained cause.
        return SimulationRuntimeExpressionError(message), None
    if (
        'non-integer float' in message
        or 'must not be bool' in message
        or 'must be int or float' in message
        or 'must be finite' in message
    ):
        # Persistent-value rejections are runtime expression errors in every
        # runtime, including construction, so the class matches the simulator.
        return SimulationRuntimeExpressionError(message), None
    if (
        'outside signed 64-bit range' in message
        or 'cannot reach a stoppable state' in message
        or 'All regions are Done' in message
        or 'Invalid configuration' in message
    ):
        return ValueError(message), None
    return RuntimeError(message), None


def _find_cmake():
    return shutil.which('cmake')


def _cmake_generator_args():
    if os.name == 'nt':
        return ['-G', 'MinGW Makefiles']
    return []


def _machine_macro_name(model):
    return to_c_public_macro_identifier(model.root_state.name, '_MACHINE')


def write_test_build_files(output_dir, model):
    macro_name = _machine_macro_name(model)
    makefile = os.path.join(output_dir, 'Makefile')
    cmakelists = os.path.join(output_dir, 'CMakeLists.txt')

    with open(makefile, 'w', encoding='utf-8') as f:
        f.write(
            'CC ?= cc\n'
            'AR ?= ar\n'
            'RANLIB ?= ranlib\n'
            'CFLAGS ?= -O2\n'
            'CPPFLAGS ?=\n'
            'WARN_CFLAGS ?= -Wall -Wextra -pedantic\n'
            'STD_CFLAGS ?= -std=c99\n'
            'PIC_CFLAGS ?= -fPIC\n'
            'LIBS ?= -lm\n'
            '\n'
            'UNAME_S := $(shell uname -s 2>/dev/null || echo Unknown)\n'
            'SHARED_NAME = libmachine.so\n'
            'SHARED_LDFLAGS = -shared\n'
            '\n'
            'ifeq ($(UNAME_S),Darwin)\n'
            'SHARED_NAME = libmachine.dylib\n'
            'SHARED_LDFLAGS = -dynamiclib\n'
            'endif\n'
            '\n'
            'all: libmachine.a $(SHARED_NAME)\n'
            '\n'
            'machine.o: machine.c machine.h\n'
            '\t$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN_CFLAGS) $(STD_CFLAGS) $(PIC_CFLAGS) -c machine.c -o $@\n'
            '\n'
            'libmachine.a: machine.o\n'
            '\t$(AR) rcs $@ machine.o\n'
            '\t$(RANLIB) $@\n'
            '\n'
            '$(SHARED_NAME): machine.o\n'
            '\t$(CC) $(CFLAGS) $(SHARED_LDFLAGS) -o $@ machine.o $(LIBS)\n'
            '\n'
            'clean:\n'
            '\t$(RM) machine.o libmachine.a libmachine.so libmachine.dylib libmachine.dll\n'
            '\n'
            '.PHONY: all clean\n'
        )

    with open(cmakelists, 'w', encoding='utf-8') as f:
        f.write(
            'cmake_minimum_required(VERSION 2.8)\n'
            'project({name} C)\n'
            '\n'
            'include_directories(${{CMAKE_CURRENT_SOURCE_DIR}})\n'
            '\n'
            'if(MSVC)\n'
            '    set(CMAKE_C_FLAGS "${{CMAKE_C_FLAGS}} /TC")\n'
            'else()\n'
            '    set(CMAKE_C_FLAGS "${{CMAKE_C_FLAGS}} -std=c99")\n'
            'endif()\n'
            '\n'
            'add_library(machine_static STATIC machine.c)\n'
            'set_target_properties(machine_static PROPERTIES OUTPUT_NAME machine)\n'
            '\n'
            'add_library(machine_shared SHARED machine.c)\n'
            'set_target_properties(\n'
            '    machine_shared\n'
            '    PROPERTIES\n'
            '    OUTPUT_NAME machine\n'
            '    COMPILE_DEFINITIONS {macro}_BUILD_SHARED=1\n'
            ')\n'
            '\n'
            'if(NOT WIN32)\n'
            '    target_link_libraries(machine_static m)\n'
            '    target_link_libraries(machine_shared m)\n'
            'endif()\n'.format(
                name=to_c_public_identifier(model.root_state.name, 'Machine'),
                macro=macro_name,
            )
        )

    return {
        'makefile': makefile,
        'cmakelists': cmakelists,
    }


def _find_built_shared_library(build_dir):
    search_dirs = [
        build_dir,
        os.path.join(build_dir, 'Release'),
        os.path.join(build_dir, 'RelWithDebInfo'),
        os.path.join(build_dir, 'Debug'),
        os.path.join(build_dir, 'MinSizeRel'),
    ]
    candidate_names = [
        'machine.dll',
        'libmachine.so',
        'libmachine.dylib',
        'machine.so',
        'machine.dylib',
    ]

    for directory in search_dirs:
        if not os.path.isdir(directory):
            continue
        for filename in candidate_names:
            path = os.path.join(directory, filename)
            if os.path.isfile(path):
                return path

    for root, _, files in os.walk(build_dir):
        for filename in files:
            if filename.lower() in {
                'machine.dll',
                'libmachine.so',
                'libmachine.dylib',
                'machine.so',
                'machine.dylib',
            }:
                return os.path.join(root, filename)

    raise FileNotFoundError(
        'Cannot find built shared library under {!r}.'.format(build_dir)
    )


def build_shared_library(output_dir, model):
    build_files = write_test_build_files(output_dir, model)
    cmake_executable = _find_cmake()
    if cmake_executable is None:
        if os.environ.get('PYFCSTM_RUN_NATIVE_TOOLCHAIN', '').strip().lower() in {
            '1', 'true', 'yes', 'on'
        }:
            pytest.fail('explicit native template suites require cmake')
        pytest.skip('cmake is required for C template build tests.')

    build_dir = os.path.join(output_dir, 'cmake-runtime-build')
    os.makedirs(build_dir, exist_ok=True)

    subprocess.run(
        [cmake_executable]
        + _cmake_generator_args()
        + [
            '-DCMAKE_POLICY_VERSION_MINIMUM=3.5',
            os.path.abspath(output_dir),
        ],
        cwd=build_dir,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    subprocess.run(
        [cmake_executable, '--build', '.', '--config', 'Release'],
        cwd=build_dir,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    return {
        'build_files': build_files,
        'build_dir': build_dir,
        'shared_lib': _find_built_shared_library(build_dir),
        'cmake': cmake_executable,
    }


def _load_runtime_library(shared_lib):
    temporary_directory = None
    dll_directory_handle = None
    load_path = shared_lib

    if os.name == 'nt':
        temporary_directory = TemporaryDirectory()
        load_path = os.path.join(temporary_directory.name, os.path.basename(shared_lib))
        shutil.copy2(shared_lib, load_path)
        if hasattr(os, 'add_dll_directory'):
            dll_directory_handle = os.add_dll_directory(temporary_directory.name)

    return ctypes.CDLL(load_path), temporary_directory, dll_directory_handle


def _collect_hook_info_rows(model):
    rows = []
    seen_abstract_paths = set()
    for scope in walk_namespaces(model.root_state):
        groups = namespace_action_groups(scope)
        for group in groups:
            for _, item in group:
                resolved = item
                seen_action_ids = set()
                while resolved.ref is not None and id(resolved) not in seen_action_ids:
                    seen_action_ids.add(id(resolved))
                    resolved = resolved.ref
                if (
                    not resolved.is_abstract
                    or id(resolved) in seen_action_ids
                    or resolved.func_name in seen_abstract_paths
                ):
                    continue
                seen_abstract_paths.add(resolved.func_name)
                rows.append({
                    'dsl_action_path': resolved.func_name,
                    'hook_field': 'on_{name}'.format(
                        name=to_c_path_identifier(resolved.func_name.split('.'))
                    ),
                    'owner_state_path': '.'.join(resolved.parent.path),
                    'action_stage': resolved.stage,
                })
    return rows


def _collect_action_paths(model):
    paths = []
    seen_paths = set()
    for scope in walk_namespaces(model.root_state):
        groups = namespace_action_groups(scope)
        for group in groups:
            for _, item in group:
                if item.func_name in seen_paths:
                    continue
                seen_paths.add(item.func_name)
                paths.append(item.func_name)
    return paths


class _ExecutionContextView:
    def __init__(self, runtime, ctx_struct):
        self._runtime = runtime
        self._vars_ptr = ctx_struct.vars
        self.action_name = runtime._action_path_from_id(ctx_struct.action_id)
        self.action_stage = runtime._stage_name_from_id(ctx_struct.action_stage_id)
        self.state_path = runtime._state_path_from_id(ctx_struct.state_id)
        self.active_leaf = runtime._state_path_from_id(ctx_struct.active_leaf_state_id)
        self.call_stage = runtime._stage_name_from_id(ctx_struct.call_stage_id)
        self.abstract_target = runtime._action_path_from_id(ctx_struct.abstract_target_id)
        self.named_ref = runtime._action_path_from_id(ctx_struct.named_ref_id)

    def get_var(self, name):
        return self._runtime._get_var_from_vars_ptr(self._vars_ptr, name)

    def has_var(self, name):
        return name in self._runtime._var_types

    def get_state_name(self):
        return self.state_path.split('.')[-1] if self.state_path else ''

    def get_full_state_path(self):
        return self.state_path

    @property
    def configuration(self):
        # Read through the generated runtime while the hook runs: it reports the
        # position of the cycle being executed, not the committed one.
        return self._runtime.configuration


class _EventContextView:
    def __init__(self, runtime, ctx_struct):
        self._runtime = runtime
        self._vars_ptr = ctx_struct.vars
        self.event_path = runtime._event_path_from_id(ctx_struct.event_id) or ''
        state_id = getattr(ctx_struct, 'current_state_id', None)
        self.current_state_path = runtime._state_path_from_id(state_id) or '' if state_id is not None else ''

    def get_var(self, name):
        return self._runtime._get_var_from_vars_ptr(self._vars_ptr, name)

    def has_var(self, name):
        return name in self._runtime._var_types

    def get_full_state_path(self):
        return self.current_state_path

    def get_state_name(self):
        return self.current_state_path.split('.')[-1] if self.current_state_path else ''


class _CPollRuntime(NativeRoleSupport):
    def __init__(
        self,
        lib,
        model,
        temporary_directories=None,
        dll_directory_handle=None,
        auto_install_event_checks=True,
        initialize=True,
    ):
        self._lib = lib
        self._model = model
        self._temporary_directories = list(temporary_directories or [])
        self._dll_directory_handle = dll_directory_handle
        self._prefix = to_c_public_identifier(model.root_state.name, 'Machine')
        self._var_types = {
            def_item.name: def_item.type for def_item in model.persistent_variables.values()
        }
        self._var_names = list(model.persistent_variables.keys())
        self._generated_var_names = {
            name: to_c_identifier(name) for name in self._var_names
        }
        self._state_paths = ['.'.join(state.path) for state in model.walk_states()]
        self._state_ids = {
            path: index for index, path in enumerate(self._state_paths)
        }
        self._event_paths = event_paths_in_id_order(model)
        self._event_ids = {
            path: index for index, path in enumerate(self._event_paths)
        }
        self._action_paths = _collect_action_paths(model)
        self._stage_names = ['enter', 'during', 'exit']
        self._event_field_names = {
            path: 'check_{name}'.format(name=to_c_path_identifier(path.split('.')))
            for path in self._event_paths
        }
        self._vars_struct = self._build_vars_struct_type()
        create_name = '{prefix}_create' if initialize else '{prefix}_create_uninitialized'
        self._machine = self._bind_function(create_name, restype=ctypes.c_void_p)()
        self._destroy = self._bind_function('{prefix}_destroy', argtypes=[ctypes.c_void_p])
        self._hot_start = self._bind_function(
            '{prefix}_hot_start',
            argtypes=[ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p],
            restype=ctypes.c_int,
        )
        self._cycle = self._bind_function(
            '{prefix}_cycle',
            argtypes=[ctypes.c_void_p],
            restype=ctypes.c_int,
        )
        self._set_hooks = self._bind_function(
            '{prefix}_set_hooks',
            argtypes=[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
        )
        self._set_event_checks = self._bind_function(
            '{prefix}_set_event_checks',
            argtypes=[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
        )
        self._vars = self._bind_function(
            '{prefix}_vars',
            argtypes=[ctypes.c_void_p],
            restype=ctypes.POINTER(self._vars_struct),
        )
        if not model.has_regions:
            # A model with regions has no single current state, so its runtime
            # does not export the single-state queries.
            self._current_state_path = self._bind_function(
                '{prefix}_current_state_path', argtypes=[ctypes.c_void_p], restype=ctypes.c_char_p
            )
        self._is_ended = self._bind_function(
            '{prefix}_is_ended', argtypes=[ctypes.c_void_p], restype=ctypes.c_int
        )
        self._last_cycle_was_delta = self._bind_function(
            '{prefix}_last_cycle_was_delta', argtypes=[ctypes.c_void_p], restype=ctypes.c_int
        )
        self._last_error = self._bind_function(
            '{prefix}_last_error', argtypes=[ctypes.c_void_p], restype=ctypes.c_char_p
        )
        self._initialize_role_io()
        self._cycle_inputs = self._bind_function(
            '{prefix}_cycle_with_inputs', argtypes=[ctypes.c_void_p, ctypes.c_void_p], restype=ctypes.c_int)
        if self._machine is None:
            raise MemoryError('failed to allocate generated C poll runtime machine.')
        if initialize:
            message = self._last_error(self._machine)
            if message and message.decode('utf-8'):
                self._raise_last_error()

        class _ContextStruct(ctypes.Structure):
            _fields_ = [
                ('state_id', ctypes.c_int),
                ('vars', ctypes.c_void_p),
                ('action_id', ctypes.c_int),
                ('action_stage_id', ctypes.c_int),
                ('active_leaf_state_id', ctypes.c_int),
                ('call_stage_id', ctypes.c_int),
                ('abstract_target_id', ctypes.c_int),
                ('named_ref_id', ctypes.c_int),
            ]

        # A model with regions has no single current state, so its event
        # context carries no state id.
        event_context_fields = [('event_id', ctypes.c_int)]
        if not model.has_regions:
            event_context_fields.append(('current_state_id', ctypes.c_int))
        event_context_fields.append(('vars', ctypes.c_void_p))

        class _EventContextStruct(ctypes.Structure):
            _fields_ = event_context_fields

        self._context_struct = _ContextStruct
        self._event_context_struct = _EventContextStruct
        self._hook_fn = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._event_check_fn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._hook_info_rows = _collect_hook_info_rows(model)
        hook_fields = [
            (row['hook_field'], self._hook_fn)
            for row in self._hook_info_rows
        ] or [('_unused_placeholder', ctypes.c_int)]
        event_fields = [
            (self._event_field_names[path], self._event_check_fn)
            for path in self._event_paths
        ] or [('_unused_placeholder', ctypes.c_int)]

        class _HooksStruct(ctypes.Structure):
            _fields_ = hook_fields

        class _EventChecksStruct(ctypes.Structure):
            _fields_ = event_fields

        self._hooks_struct = _HooksStruct
        self._event_checks_struct = _EventChecksStruct
        self._hook_callbacks = []
        self._hook_values = None
        self._event_check_callbacks = []
        self._event_check_values = None
        self._current_cycle_event_ids = set()

        if auto_install_event_checks and self._event_paths:
            self.install_event_checks()

    def close(self):
        if self._machine:
            self._destroy(self._machine)
            self._machine = None
        if os.name == 'nt' and self._lib is not None and getattr(self._lib, '_handle', None):
            free_library = ctypes.windll.kernel32.FreeLibrary
            free_library.argtypes = [ctypes.c_void_p]
            free_library.restype = ctypes.c_int
            free_library(self._lib._handle)
        self._lib = None
        if self._dll_directory_handle is not None:
            self._dll_directory_handle.close()
            self._dll_directory_handle = None
        for temporary_directory in reversed(self._temporary_directories):
            temporary_directory.cleanup()
        self._temporary_directories = []

    def _bind_function(self, template, argtypes=None, restype=None):
        fn = getattr(self._lib, template.format(prefix=self._prefix))
        if argtypes is not None:
            fn.argtypes = argtypes
        if restype is not None:
            fn.restype = restype
        return fn

    def _build_vars_struct_type(self):
        field_defs = []
        for def_item in self._model.persistent_variables.values():
            if def_item.type == 'int':
                field_defs.append((to_c_identifier(def_item.name), ctypes.c_longlong))
            else:
                field_defs.append((to_c_identifier(def_item.name), ctypes.c_double))
        if not field_defs:
            field_defs = [('_unused_placeholder', ctypes.c_int)]

        class _VarsStruct(ctypes.Structure):
            _fields_ = field_defs

        return _VarsStruct

    def _raise_last_error(self):
        message = self._last_error(self._machine)
        text = message.decode('utf-8') if message else 'unknown C runtime error'
        error, cause = _runtime_exception_from_message(text)
        if cause is not None:
            raise error from cause
        raise error

    def _state_path_from_id(self, state_id):
        if state_id < 0 or state_id >= len(self._state_paths):
            return None
        return self._state_paths[state_id]

    def _action_path_from_id(self, action_id):
        if action_id < 0 or action_id >= len(self._action_paths):
            return None
        return self._action_paths[action_id]

    def _event_path_from_id(self, event_id):
        if event_id < 0 or event_id >= len(self._event_paths):
            return None
        return self._event_paths[event_id]

    def _stage_name_from_id(self, stage_id):
        if stage_id < 0 or stage_id >= len(self._stage_names):
            return None
        return self._stage_names[stage_id]

    def _get_var_from_vars_ptr(self, vars_ptr, name):
        values = ctypes.cast(vars_ptr, ctypes.POINTER(self._vars_struct)).contents
        return getattr(values, self._generated_var_names[name])

    def _get_var_from_ptr(self, machine_ptr, name):
        return self._get_var_from_vars_ptr(self._vars(machine_ptr), name)

    def _resolve_state_id(self, initial_state):
        if isinstance(initial_state, int):
            return initial_state
        if not isinstance(initial_state, str):
            raise TypeError('initial_state must be an int state id or a state-path string.')
        if initial_state not in self._state_ids:
            raise ValueError('Unknown state path: {!r}'.format(initial_state))
        return self._state_ids[initial_state]

    def _resolve_event_id(self, event_ref):
        if isinstance(event_ref, int):
            return event_ref
        if not isinstance(event_ref, str):
            raise TypeError('event items must be integers or event-path strings.')
        if not event_ref:
            raise ValueError('event items cannot be empty strings.')

        if self._model.has_regions and not self.is_ended:
            return self._resolve_event_id_by_configuration(event_ref)

        current_path_tuple = self.current_state_path
        current_path = '.'.join(current_path_tuple) if current_path_tuple is not None else None
        root_path = '.'.join(self._model.root_state.path)

        if current_path is None:
            if event_ref not in self._event_ids:
                raise ValueError('Cannot resolve event path after runtime end: {!r}'.format(event_ref))
            return self._event_ids[event_ref]

        if event_ref.startswith('/'):
            remaining = event_ref[1:]
            if not remaining:
                raise ValueError("Absolute event reference cannot be just '/'.")
            resolved = root_path + '.' + remaining
        elif event_ref.startswith('.'):
            dot_count = len(event_ref) - len(event_ref.lstrip('.'))
            remaining = event_ref[dot_count:]
            if not remaining:
                raise ValueError(
                    'Parent-relative event reference cannot end with dots: {!r}'.format(event_ref)
                )
            parts = current_path.split('.')
            if dot_count >= len(parts):
                raise ValueError(
                    'Parent-relative event reference goes beyond root state: {!r}'.format(event_ref)
                )
            resolved = '.'.join(parts[:-dot_count] + [remaining])
        elif event_ref in self._event_ids:
            resolved = event_ref
        else:
            resolved = current_path + '.' + event_ref

        if resolved not in self._event_ids:
            raise ValueError('Unknown event path: {!r}'.format(event_ref))
        return self._event_ids[resolved]

    def hot_start(self, initial_state, initial_vars, parameters=None):
        if set(initial_vars.keys()) != set(self._var_names):
            raise ValueError('initial_vars must provide all variables exactly once.')
        values = self._create_initial_vars(initial_vars)
        if self._model.has_regions and isinstance(initial_state, str) and '{' in initial_state:
            # The position of a model with regions is a tree, written as
            # configuration text and parsed by the generated runtime itself.
            # A plain state path names one state and goes through its id.
            self.hot_start_at(initial_state, values, parameters)
            return
        state_id = self._resolve_state_id(initial_state)
        self._hot_start_with_parameters(state_id, values, parameters)

    def _create_initial_vars(self, initial_vars):
        values = self._vars_struct()
        if not self._var_names:
            values._unused_placeholder = 0
        for name, value in initial_vars.items():
            source = "initial_vars[{!r}]".format(name)
            if type(value) is bool:
                raise SimulationRuntimeExpressionError('{} must not be bool'.format(source))
            if type(value) not in (int, float):
                raise SimulationRuntimeExpressionError(
                    '{} must be int or float, got {}'.format(
                        source, type(value).__name__
                    )
                )
            if type(value) is float and not math.isfinite(value):
                raise SimulationRuntimeExpressionError(
                    '{} for variable {!r} declared {} must be finite, got {!r}'.format(
                        source, name, self._var_types[name], value
                    )
                )
            if self._var_types[name] == 'int' and type(value) is float:
                if value != int(value):
                    raise SimulationRuntimeExpressionError(
                        "Variable {!r} is int type, cannot assign float {!r}; "
                        "non-integer float from {}".format(name, value, source)
                    )
                value = int(value)
            elif self._var_types[name] == 'float':
                value = float(value)
                if not math.isfinite(value):
                    raise SimulationRuntimeExpressionError(
                        '{} for variable {!r} declared float must be finite, got {!r}'.format(
                            source, name, value
                        )
                    )
            setattr(values, self._generated_var_names[name], value)
        return values

    def install_hooks(self, callback_map):
        if not self._hook_info_rows:
            return

        callbacks = []
        kwargs = {}
        for row in self._hook_info_rows:
            field_name = row['hook_field']
            py_callback = callback_map.get(field_name)
            if py_callback is None:
                kwargs[field_name] = self._hook_fn()
                continue

            def _make_callback(fn):
                @self._hook_fn
                def _callback(machine_ptr, ctx_ptr, user_data):
                    ctx = ctypes.cast(ctx_ptr, ctypes.POINTER(self._context_struct)).contents
                    fn(_ExecutionContextView(self, ctx))

                return _callback

            callback = _make_callback(py_callback)
            callbacks.append(callback)
            kwargs[field_name] = callback

        self._hook_callbacks = callbacks
        self._hook_values = self._hooks_struct(**kwargs)
        self._set_hooks(self._machine, ctypes.byref(self._hook_values), None)

    def install_event_checks(self, callback_map=None):
        if not self._event_paths:
            return

        callback_map = callback_map or {}
        callbacks = []
        kwargs = {}

        for event_path in self._event_paths:
            field_name = self._event_field_names[event_path]
            py_callback = callback_map.get(field_name)

            if py_callback is None:
                def _make_default_callback(expected_path):
                    @self._event_check_fn
                    def _callback(machine_ptr, ctx_ptr, user_data):
                        (void_machine_ptr, void_user_data) = (machine_ptr, user_data)
                        del void_machine_ptr, void_user_data
                        return 1 if self._event_ids[expected_path] in self._current_cycle_event_ids else 0

                    return _callback

                callback = _make_default_callback(event_path)
            else:
                def _make_callback(fn):
                    @self._event_check_fn
                    def _callback(machine_ptr, ctx_ptr, user_data):
                        (void_machine_ptr, void_user_data) = (machine_ptr, user_data)
                        del void_machine_ptr, void_user_data
                        ctx = ctypes.cast(ctx_ptr, ctypes.POINTER(self._event_context_struct)).contents
                        return 1 if fn(_EventContextView(self, ctx)) else 0

                    return _callback

                callback = _make_callback(py_callback)

            callbacks.append(callback)
            kwargs[field_name] = callback

        self._event_check_callbacks = callbacks
        self._event_check_values = self._event_checks_struct(**kwargs)
        self._set_event_checks(self._machine, ctypes.byref(self._event_check_values), None)

        message = self._last_error(self._machine)
        if message and message.decode('utf-8'):
            self._raise_last_error()

    def cycle(self, events=None, *, inputs=None):
        if self.is_ended:
            self._current_cycle_event_ids = set()
            try:
                if self._cycle(self._machine) != 1:
                    self._raise_last_error()
            finally:
                self._current_cycle_event_ids = set()
            return
        if events is None:
            event_ids = set()
        else:
            event_ids = {self._resolve_event_id(item) for item in events}

        self._current_cycle_event_ids = event_ids
        try:
            if inputs is None:
                success = self._cycle(self._machine)
            else:
                values = self._input_values(inputs)
                success = self._cycle_inputs(self._machine, ctypes.byref(values))
            if success != 1:
                self._raise_last_error()
        finally:
            self._current_cycle_event_ids = set()

    @property
    def vars(self):
        return {name: self._get_var_from_ptr(self._machine, name) for name in self._var_names}

    @property
    def is_ended(self):
        return bool(self._is_ended(self._machine))

    @property
    def last_cycle_was_delta(self):
        return bool(self._last_cycle_was_delta(self._machine))

    @property
    def current_state_path(self):
        if self._model.has_regions:
            raise AttributeError('a model with regions has no single current state')
        value = self._current_state_path(self._machine)
        if not value:
            return None
        return tuple(value.decode('utf-8').split('.'))

    def get_abstract_hook_map(self):
        return {
            row['dsl_action_path']: row['hook_field']
            for row in self._hook_info_rows
        }


@contextmanager
def render_c_artifacts(dsl_code):
    ast_node = parse_with_grammar_entry(
        textwrap.dedent(dsl_code).strip(),
        entry_name='state_machine_dsl',
    )
    model = parse_dsl_node_to_state_machine(ast_node)

    with TemporaryDirectory() as td:
        template_dir = extract_template('c_poll', td)
        output_dir = os.path.join(td, 'out')
        StateMachineCodeRenderer(template_dir).render(model=model, output_dir=output_dir)
        build_info = build_shared_library(output_dir, model)
        yield {
            'model': model,
            'output_dir': output_dir,
            'machine_h_file': os.path.join(output_dir, 'machine.h'),
            'machine_c_file': os.path.join(output_dir, 'machine.c'),
            'readme_file': os.path.join(output_dir, 'README.md'),
            'readme_zh_file': os.path.join(output_dir, 'README_zh.md'),
            'shared_lib': build_info['shared_lib'],
            'build_dir': build_info['build_dir'],
            'build_files': build_info['build_files'],
            'cmake': build_info['cmake'],
        }


@contextmanager
def render_c_runtime(dsl_code, auto_install_event_checks=True):
    with render_c_artifacts(dsl_code) as artifacts:
        lib, runtime_tempdir, dll_directory_handle = _load_runtime_library(artifacts['shared_lib'])
        temporary_directories = [runtime_tempdir] if runtime_tempdir is not None else []
        runtime = _CPollRuntime(
            lib,
            artifacts['model'],
            temporary_directories=temporary_directories,
            dll_directory_handle=dll_directory_handle,
            auto_install_event_checks=auto_install_event_checks,
        )
        try:
            yield runtime, artifacts
        finally:
            runtime.close()


def build_c_runtime(dsl_code, initial_state=None, initial_vars=None, auto_install_event_checks=True, parameters=None, path=None, compact=False):
    ast_node = parse_with_grammar_entry(
        textwrap.dedent(dsl_code).strip(),
        entry_name='state_machine_dsl',
    )
    model = parse_dsl_node_to_state_machine(ast_node, path=path)

    tempdir = TemporaryDirectory()
    template_dir = configured_template(
        'c_poll', tempdir.name, **({'compact_storage': True} if compact else {})
    )
    output_dir = os.path.join(tempdir.name, 'out')
    StateMachineCodeRenderer(template_dir).render(model=model, output_dir=output_dir)
    build_info = build_shared_library(output_dir, model)

    lib, runtime_tempdir, dll_directory_handle = _load_runtime_library(build_info['shared_lib'])
    temporary_directories = [tempdir]
    if runtime_tempdir is not None:
        temporary_directories.append(runtime_tempdir)
    runtime = _CPollRuntime(
        lib,
        model,
        temporary_directories=temporary_directories,
        dll_directory_handle=dll_directory_handle,
        auto_install_event_checks=auto_install_event_checks,
        initialize=initial_state is None and initial_vars is None and parameters is None,
    )
    configured = False
    try:
        if initial_state is not None:
            runtime.hot_start(initial_state, initial_vars or {}, parameters)
        elif initial_vars is not None or parameters is not None:
            runtime.initialize_with_values(initial_vars, parameters)
            if auto_install_event_checks and runtime._event_paths:
                runtime.install_event_checks()
        configured = True
        return runtime
    finally:
        if not configured:
            runtime.close()
