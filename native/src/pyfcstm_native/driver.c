/**
 * @file
 * Load trusted model images and expose their lifetime and tick protocol.
 *
 * No Python entry point accepts an integer address. See driver.h for GIL
 * and reference conventions. The PyDoc_STRVAR strings below describe the
 * positional Python API and supply signatures for inspect.signature.
 */
#include "driver.h"
#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

static PyTypeObject LibraryType = {PyVarObject_HEAD_INIT(NULL, 0)};
static PyTypeObject SessionType = {PyVarObject_HEAD_INIT(NULL, 0)};

/** Clear weak references before unmapping the image, including a partially loaded one. */
static void library_dealloc(Library *self)
{
    if (self->weakrefs) PyObject_ClearWeakRefs((PyObject *)self);
    if (self->handle) {
#ifdef _WIN32
        FreeLibrary((HMODULE)self->handle);
#else
        dlclose(self->handle);
#endif
    }
    PyObject_Del(self);
}

/**
 * Map a trusted file and locate its ABI entry point without calling it.
 *
 * @param[out] library Takes ownership of any opened handle, even if lookup fails.
 * @param filename Filesystem path as a Python Unicode string.
 * @return An entry valid until unload, or NULL. A missing symbol leaves
 *     the ImportError to open_model. Loader and path errors set an exception here.
 */
static FCLoadModel load_entry(Library *library, PyObject *filename)
{
#ifdef _WIN32
    wchar_t *path = PyUnicode_AsWideCharString(filename, NULL);
    DWORD error;
    if (!path) return NULL;
    library->handle = LoadLibraryExW(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    error = GetLastError();
    PyMem_Free(path);
    if (!library->handle) {
        PyErr_SetFromWindowsErr((int)error);
        return NULL;
    }
    return (FCLoadModel)GetProcAddress((HMODULE)library->handle, "pyfcstm_model_api");
#else
    PyObject *path = PyUnicode_EncodeFSDefault(filename);
    if (!path) return NULL;
    library->handle = dlopen(PyBytes_AS_STRING(path), RTLD_NOW | RTLD_LOCAL);
    Py_DECREF(path);
    if (!library->handle) {
        PyErr_SetString(PyExc_OSError, dlerror());
        return NULL;
    }
    return (FCLoadModel)dlsym(library->handle, "pyfcstm_model_api");
#endif
}

/**
 * Return a new library only after checking ABI, table size, model key and layout.
 *
 * The argument tuple holds the trusted path and two expected digests.
 * Decrementing a rejected library releases any handle acquired by load_entry.
 */
static PyObject *open_model(PyObject *unused, PyObject *args)
{
    PyObject *filename;
    const char *key, *layout;
    Library *library;
    FCLoadModel load;
    const FCModel *api;
    if (!PyArg_ParseTuple(args, "Uss", &filename, &key, &layout)) return NULL;
    library = PyObject_New(Library, &LibraryType);
    if (!library) return NULL;
    library->weakrefs = NULL;
    library->handle = NULL;
    load = load_entry(library, filename);
    if (!load) {
        Py_DECREF(library);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_ImportError, "Missing pyfcstm_model_api");
        return NULL;
    }
    api = load();
    if (!api || api->abi != FC_MODEL_ABI || api->size != sizeof(FCModel) ||
        strcmp(api->key, key) || strcmp(api->layout, layout)) {
        Py_DECREF(library);
        PyErr_SetString(PyExc_ImportError, "Incompatible simulation model ABI, key or layout");
        return NULL;
    }
    library->api = api;
    return (PyObject *)library;
}

/** Return 1 for a live, idle session or 0 with RuntimeError set. */
int fc_available(Session *self)
{
    if (!self->state || self->busy || self->pending) {
        PyErr_SetString(PyExc_RuntimeError, self->state ?
                        "Simulation is already running" : "Simulation is closed");
        return 0;
    }
    return 1;
}

/**
 * Destroy model-owned state while its DLL is still pinned, then drop scratch
 * storage and the library reference. Safe after partial initialization or close.
 */
static void release_session(Session *self)
{
    if (self->state) {
        self->library->api->destroy(self->state);
        self->state = NULL;
    }
    PyMem_Free(self->inputs);
    self->inputs = NULL;
    Py_CLEAR(self->library);
}

/** Release the session's resources and its Python object storage. */
static void session_dealloc(Session *self)
{
    release_session(self);
    PyObject_Del(self);
}

/** Close an idle session and return None. Repeated closes are harmless. */
static PyObject *session_close(Session *self, PyObject *unused)
{
    if (self->state && !fc_available(self)) return NULL;
    release_session(self);
    Py_RETURN_NONE;
}

/**
 * Apply the position, variable and parameter tuple to a newly allocated state.
 *
 * The model consumes the borrowed start options synchronously. Free both
 * temporary arrays on every exit.
 * @return Zero on success or -1 with the original conversion or model error.
 */
static int initialize(Session *session, PyObject *data)
{
    const FCModel *api = session->library->api;
    size_t size = api->nvars + api->nparams;
    FCValue *values = fc_array(size, sizeof(*values));
    uint8_t *mask;
    FCStart options;
    int result = -1;
    if (!values) return -1;
    mask = fc_array(size, sizeof(*mask));
    if (mask && fc_start_options(api, data, &options, values, mask) == 0) {
        if (api->start(session->state, &options)) result = 0;
        else fc_execution_error(api, session->state, 0);
    }
    PyMem_Free(mask);
    PyMem_Free(values);
    return result;
}

/**
 * Allocate a state for the supplied start tuple and pin its library.
 * Return a new session or release every partially acquired resource on failure.
 */
static PyObject *new_session(Library *self, PyObject *data)
{
    Session *session = PyObject_New(Session, &SessionType);
    if (!session) return NULL;
    session->busy = session->pending = session->fast = 0;
    Py_INCREF(self);
    session->library = self;
    session->inputs = fc_array(self->api->ninputs, sizeof(FCValue));
    session->state = self->api->create();
    if (!session->inputs || !session->state || initialize(session, data) < 0) {
        Py_DECREF(session);
        if (!PyErr_Occurred()) PyErr_NoMemory();
        return NULL;
    }
    return (PyObject *)session;
}

/**
 * Validate one input row and event tuple before advancing an idle session.
 *
 * Success returns None and leaves a pending tick for snapshot and finish.
 * On a model error, advance restores the previous committed state.
 */
static PyObject *session_begin(Session *self, PyObject *args)
{
    const FCModel *api;
    PyObject *row, *events;
    int32_t *ids;
    size_t n;
    int result;
    if (!fc_available(self)) return NULL;
    api = self->library->api;
    if (!PyArg_ParseTuple(args, "OO!", &row, &PyTuple_Type, &events)) return NULL;
    if (fc_row(api, row, self->inputs) < 0) return NULL;
    n = (size_t)PyTuple_GET_SIZE(events);
    ids = fc_array(n, sizeof(*ids));
    if (!ids) return NULL;
    if (fc_events(api, events, ids) < 0) {
        PyMem_Free(ids);
        return NULL;
    }
    result = api->advance(self->state, ids, n, self->inputs, FC_OBSERVE);
    PyMem_Free(ids);
    if (result <= 0) return fc_execution_error(api, self->state, result);
    self->pending = 1;
    Py_RETURN_NONE;
}

/**
 * Resolve a provisional tick from the Python caller's finally block.
 *
 * Only Py_True commits. Other values restore the previous state. A failed
 * begin leaves nothing to resolve, so finish can always return None.
 */
static PyObject *session_finish(Session *self, PyObject *commit)
{
    if (self->pending) {
        if (commit != Py_True) self->library->api->restore(self->state);
        self->pending = 0;
    }
    Py_RETURN_NONE;
}

/** Permit bound calls only when flag is Py_True on an idle session. Return None. */
static PyObject *enable_fast(Session *self, PyObject *flag)
{
    if (!fc_available(self)) return NULL;
    self->fast = flag == Py_True;
    Py_RETURN_NONE;
}

/** Box the committed unsigned cycle count of an idle session. */
static PyObject *session_count(Session *self, void *unused)
{
    if (!fc_available(self)) return NULL;
    return PyLong_FromUnsignedLongLong(self->state->count);
}

/**
 * Copy the active configuration as UTF-8 text, or return None after termination.
 * The model reports the required byte count excluding the trailing NUL.
 */
static PyObject *position(Session *self)
{
    const FCModel *api = self->library->api;
    size_t size;
    char *buffer;
    PyObject *text;
    if (*self->state->ended) Py_RETURN_NONE;
    size = api->position(self->state, NULL, 0);
    if (!size || size >= (size_t)PY_SSIZE_T_MAX) {
        PyErr_SetString(PyExc_ValueError, "Cannot format native configuration");
        return NULL;
    }
    buffer = fc_array(size + 1, 1);
    if (!buffer) return NULL;
    api->position(self->state, buffer, size + 1);
    text = PyUnicode_DecodeUTF8(buffer, (Py_ssize_t)size, NULL);
    PyMem_Free(buffer);
    return text;
}

/**
 * Copy journal entries to ordered pairs of transition and event IDs before
 * another tick can overwrite the model's journal buffer.
 */
static PyObject *observations(Session *self)
{
    const FCTaken *taken = self->state->journal.items;
    size_t i, count = self->state->journal.size;
    PyObject *items = PyTuple_New((Py_ssize_t)count);
    if (!items) return NULL;
    for (i = 0; i < count; ++i) {
        PyObject *item = Py_BuildValue("(ii)", taken[i].transition, taken[i].event);
        if (!item) {
            Py_DECREF(items);
            return NULL;
        }
        PyTuple_SET_ITEM(items, i, item);
    }
    return items;
}

/**
 * Copy an idle or provisional state into an independent Python tuple.
 *
 * Block mutation while creating the tuple. Allocation failures release all
 * partial objects and leave the pending flag untouched for the caller's finish.
 */
static PyObject *snapshot(Session *self, PyObject *unused)
{
    const FCModel *api;
    FCState *s;
    PyObject *values, *params, *inputs, *text, *events, *result = NULL;
    if (!self->pending && !fc_available(self)) return NULL;
    api = self->library->api;
    s = self->state;
    self->busy = 1;
    text = position(self);
    values = text ? fc_values(api->vars, api->nvars, s->vars) : NULL;
    params = values ? fc_values(api->params, api->nparams, s->params) : NULL;
    inputs = params ? fc_values(api->inputs, api->ninputs, s->inputs) : NULL;
    events = inputs ? observations(self) : NULL;
    if (events) {
        result = Py_BuildValue("(KiiOOOOO)", (unsigned long long)s->count, *s->delta, *s->started,
                               text, values, params, *s->has_inputs ? inputs : Py_None, events);
    }
    Py_XDECREF(events);
    Py_XDECREF(inputs);
    Py_XDECREF(params);
    Py_XDECREF(values);
    Py_XDECREF(text);
    self->busy = 0;
    return result;
}

PyDoc_STRVAR(module_doc,
    "Load a trusted model and execute its private simulation ABI.\n"
    "\n"
    "The matching :mod:`pyfcstm.simulate` package resolves names, validates\n"
    "the requested features and translates model errors. This module uses\n"
    "positional arguments in declaration order. All indices are zero-based.\n"
    "\n"
    "For a prepared meter with two persistent values, one parameter and\n"
    "two inputs, use its verified ``path``, model ``key`` and ``layout`` digest::\n"
    "\n"
    "    >>> from pyfcstm_native import _driver\n"
    "    >>> library = _driver.open_model(path, key, layout)\n"
    "    >>> session = library.create((None, (None, None), (None,)))\n"
    "    >>> try:\n"
    "    ...     session.begin((2, 3.0), ())\n"
    "    ...     session.finish(True)\n"
    "    ...     print(session.count)\n"
    "    ... finally:\n"
    "    ...     session.close()\n"
    "    1");

PyDoc_STRVAR(library_doc,
    "Handle to a loaded model and its validated function table.\n"
    "\n"
    "Created by :func:`open_model`. Sessions and packed inputs retain this\n"
    "object so the loader can release the image after its last user exits.");

PyDoc_STRVAR(session_doc,
    "Independent execution state created by :meth:`Library.create`.\n"
    "\n"
    "Use :meth:`begin` and :meth:`finish` to stage a single step, or run\n"
    "a validated input packet through :meth:`run_many`. A session permits\n"
    "one operation at a time. Closing it also invalidates all bound steps.");

PyDoc_STRVAR(open_model_doc,
    "open_model($module, path, key, layout, /)\n"
    "--\n"
    "\n"
    "Load a trusted model and check its binary interface and identity.\n"
    "\n"
    "The platform loader may execute library initializers before validation.\n"
    "The identity checks detect stale builds and do not provide a sandbox.\n"
    "\n"
    ":param path: Absolute path of the host shared library.\n"
    ":type path: str\n"
    ":param key: Content digest embedded in the generated library.\n"
    ":type key: str\n"
    ":param layout: Expected digest of the declaration and event order.\n"
    ":type layout: str\n"
    ":return: A handle that owns the loaded image.\n"
    ":rtype: Library\n"
    ":raises TypeError: The path or identity has the wrong type.\n"
    ":raises OSError: The platform loader could not open the library.\n"
    ":raises ImportError: The entry point, ABI, key or layout is incompatible.");

PyDoc_STRVAR(create_doc,
    "create($self, start, /)\n"
    "--\n"
    "\n"
    "Allocate an independent session and initialize its state.\n"
    "\n"
    ":param start: Tuple of position, persistent values and parameters.\n"
    "    Use ``None`` for a cold start and for each omitted default value.\n"
    "    Hot starts require a position and a complete set of values.\n"
    ":type start: tuple\n"
    ":return: The initialized session before its first tick.\n"
    ":rtype: Session\n"
    ":raises TypeError: A column or its value has the wrong type.\n"
    ":raises ValueError: The initial position, values or shape are invalid.\n"
    ":raises OverflowError: A value exceeds the native representation.");

PyDoc_STRVAR(pack_doc,
    "pack($self, cases, independent, /)\n"
    "--\n"
    "\n"
    "Validate and copy input rows before executing any steps.\n"
    "\n"
    ":param cases: Tuples of ``(start, prefix_length, rows)``. A row holds\n"
    "    an input tuple and an ordered tuple of event IDs. The prefix is\n"
    "    included in the rows. For a live session supply exactly one segment\n"
    "    with start ``None`` and zero prefix length.\n"
    ":type cases: tuple\n"
    ":param independent: Whether each case supplies its own initial state.\n"
    ":type independent: bool\n"
    ":return: Immutable inputs bound to the model identity.\n"
    ":rtype: Packet\n"
    ":raises TypeError: The supplied records or columns have the wrong type.\n"
    ":raises ValueError: A boundary, event or column is invalid.\n"
    ":raises OverflowError: A number or buffer size exceeds the native range.");

PyDoc_STRVAR(run_cases_doc,
    "run_cases($self, packet, selection, record, transitions, stop, /)\n"
    "--\n"
    "\n"
    "Replay independent cases in input order, resetting the state per case.\n"
    "\n"
    "The loop releases the GIL in bounded chunks. Model errors are stored\n"
    "in the corresponding result. An interrupt discards the partial batch.\n"
    "\n"
    ":param packet: Cases packed with ``independent=True``.\n"
    ":type packet: Packet\n"
    ":param selection: Persistent column indices in result order.\n"
    ":type selection: tuple\n"
    ":param record: Retain each test step's values and Delta flag.\n"
    ":type record: bool\n"
    ":param transitions: Retain committed transitions for both phases.\n"
    ":type transitions: bool\n"
    ":param stop: Leave later cases unstarted after the first error.\n"
    ":type stop: bool\n"
    ":return: The results, including entries for any unstarted cases.\n"
    ":rtype: Results\n"
    ":raises TypeError: The packet or selection has the wrong type.\n"
    ":raises ValueError: The model identity, packet kind or column is invalid.\n"
    ":raises OverflowError: A result buffer or counter is too large.");

PyDoc_STRVAR(run_many_doc,
    "run_many($self, packet, selection, record, transitions, stop, /)\n"
    "--\n"
    "\n"
    "Continue from the live session with one packed segment.\n"
    "\n"
    "A model error or an interrupt preserves the last committed state.\n"
    "The session remains busy while native chunks run without the GIL.\n"
    "\n"
    ":param packet: One segment packed with ``independent=False``.\n"
    ":type packet: Packet\n"
    ":param selection: Persistent column indices in result order.\n"
    ":type selection: tuple\n"
    ":param record: Include values and Delta flags for committed steps.\n"
    ":type record: bool\n"
    ":param transitions: Include transition and event IDs for each step.\n"
    ":type transitions: bool\n"
    ":param stop: Batch stop policy. A single segment always ends on error.\n"
    ":type stop: bool\n"
    ":return: One outcome containing the committed length and any error.\n"
    ":rtype: Results\n"
    ":raises RuntimeError: The session is closed or already in use.\n"
    ":raises TypeError: The packet or selection has the wrong type.\n"
    ":raises ValueError: The model, packet kind or column is invalid.\n"
    ":raises OverflowError: A result buffer or counter is too large.");

PyDoc_STRVAR(bind_doc,
    "bind($self, output, order, choices, /)\n"
    "--\n"
    "\n"
    "Resolve one scalar feedback operation on this session.\n"
    "\n"
    ":param output: Persistent column to return after each step.\n"
    ":type output: int\n"
    ":param order: Permutation of the model input indices.\n"
    ":type order: tuple\n"
    ":param choices: Allowed event IDs in slot order, or an empty tuple.\n"
    ":type choices: tuple\n"
    ":return: A one-argument callable retaining the session.\n"
    ":rtype: callable\n"
    ":raises RuntimeError: The session is closed or busy.\n"
    ":raises TypeError: A selector has the wrong type.\n"
    ":raises ValueError: A column or event ID is out of range.");

PyDoc_STRVAR(enable_fast_doc,
    "enable_fast($self, enabled, /)\n"
    "--\n"
    "\n"
    "Allow or revoke calls through all bindings of this session.\n"
    "\n"
    "The runtime revokes bindings while it samples inputs or tracks history.\n"
    "\n"
    ":param enabled: Only ``True`` enables the bound path.\n"
    ":type enabled: bool\n"
    ":return: No result.\n"
    ":rtype: None\n"
    ":raises RuntimeError: The session is closed or busy.");

PyDoc_STRVAR(begin_doc,
    "begin($self, inputs, events, /)\n"
    "--\n"
    "\n"
    "Stage a tick for inspection before advancing external input sources.\n"
    "\n"
    "After success call :meth:`finish` exactly once. A staged tick is visible\n"
    "to :meth:`snapshot` but prevents another step or close.\n"
    "\n"
    ":param inputs: Complete numeric input row in declaration order.\n"
    ":type inputs: tuple\n"
    ":param events: Ordered event IDs. Repeated IDs are preserved.\n"
    ":type events: tuple\n"
    ":return: No result. Read the provisional state through :meth:`snapshot`.\n"
    ":rtype: None\n"
    ":raises RuntimeError: The session is unavailable or execution cannot settle.\n"
    ":raises TypeError: The row or its values have the wrong type.\n"
    ":raises ValueError: A shape, event or expression is invalid.\n"
    ":raises OverflowError: A value or the tick counter is out of range.");

PyDoc_STRVAR(finish_doc,
    "finish($self, commit, /)\n"
    "--\n"
    "\n"
    "Finalize the pending single tick, if present.\n"
    "\n"
    ":param commit: Pass ``True`` to commit. Any other value restores the\n"
    "    preceding state, inputs, count and Delta flag.\n"
    ":type commit: bool\n"
    ":return: No result. Safe to call after validation failed before staging.\n"
    ":rtype: None");

PyDoc_STRVAR(snapshot_doc,
    "snapshot($self, /)\n"
    "--\n"
    "\n"
    "Copy the current state, including a pending tick when present.\n"
    "\n"
    ":return: Count, Delta flag, started flag, position text, persistent\n"
    "    values, parameters, last inputs and recorded transition/event pairs.\n"
    "    A terminated state has no position. Inputs are ``None`` before sampling.\n"
    ":rtype: tuple\n"
    ":raises RuntimeError: The session is closed or running a segment.\n"
    ":raises ValueError: The model could not format its configuration.");

PyDoc_STRVAR(close_doc,
    "close($self, /)\n"
    "--\n"
    "\n"
    "Release this session's model state and input buffer.\n"
    "\n"
    "Existing bindings will reject further calls. Closing twice is harmless.\n"
    "\n"
    ":return: No result.\n"
    ":rtype: None\n"
    ":raises RuntimeError: An execution or provisional tick is still in progress.");

PyDoc_STRVAR(count_doc,
    "Number of committed ticks, including Delta and termination.\n"
    "\n"
    ":type: int\n"
    ":raises RuntimeError: The session is closed, busy or has a pending tick.");

static PyMethodDef library_methods[] = {
    {"pack", (PyCFunction)fc_pack, METH_VARARGS, pack_doc},
    {"run_cases", (PyCFunction)fc_run_cases, METH_VARARGS, run_cases_doc},
    {"create", (PyCFunction)new_session, METH_O, create_doc},
    {NULL}
};

static PyMethodDef session_methods[] = {
    {"run_many", (PyCFunction)fc_run_many, METH_VARARGS, run_many_doc},
    {"bind", (PyCFunction)fc_bind, METH_VARARGS, bind_doc},
    {"enable_fast", (PyCFunction)enable_fast, METH_O, enable_fast_doc},
    {"begin", (PyCFunction)session_begin, METH_VARARGS, begin_doc},
    {"finish", (PyCFunction)session_finish, METH_O, finish_doc},
    {"snapshot", (PyCFunction)snapshot, METH_NOARGS, snapshot_doc},
    {"close", (PyCFunction)session_close, METH_NOARGS, close_doc},
    {NULL}
};

static PyGetSetDef session_properties[] = {
    {"count", (getter)session_count, NULL, count_doc, NULL},
    {NULL}
};

PyDoc_STRVAR(version_doc,
    "release_version($module, /)\n--\n\n"
    "Read the release embedded when this extension was compiled.\n"
    "\n"
    ":return: The pyfcstm version required by the loaded binary.\n"
    ":rtype: str");

/** Return the build version even if the installed metadata has since changed. */
static PyObject *release_version(PyObject *module, PyObject *unused)
{
    return PyUnicode_FromString(PYFCSTM_NATIVE_VERSION);
}

static PyMethodDef methods[] = {
    {"release_version", release_version, METH_NOARGS, version_doc},
    {"open_model", open_model, METH_VARARGS, open_model_doc},
    {NULL}
};

static struct PyModuleDef driver_module = {
    PyModuleDef_HEAD_INIT, "_driver", module_doc, -1, methods
};

/**
 * Prepare the private types before exposing open_model. Return the new
 * module, or NULL with the first type or module initialization error.
 */
PyMODINIT_FUNC PyInit__driver(void)
{
    LibraryType.tp_name = "pyfcstm_native.Library";
    LibraryType.tp_doc = library_doc;
    LibraryType.tp_basicsize = sizeof(Library);
    LibraryType.tp_flags = Py_TPFLAGS_DEFAULT;
    LibraryType.tp_weaklistoffset = offsetof(Library, weakrefs);
    LibraryType.tp_methods = library_methods;
    LibraryType.tp_dealloc = (destructor)library_dealloc;
    SessionType.tp_name = "pyfcstm_native.Session";
    SessionType.tp_doc = session_doc;
    SessionType.tp_basicsize = sizeof(Session);
    SessionType.tp_flags = Py_TPFLAGS_DEFAULT;
    SessionType.tp_methods = session_methods;
    SessionType.tp_getset = session_properties;
    SessionType.tp_dealloc = (destructor)session_dealloc;
    if (PyType_Ready(&LibraryType) < 0 || PyType_Ready(&SessionType) < 0) return NULL;
    if (fc_init_packets() < 0 || fc_init_results() < 0 || fc_init_binding() < 0) return NULL;
    return PyModule_Create(&driver_module);
}
