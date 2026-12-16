/* Private driver objects. A session keeps its library loaded even after the
 * factory has closed. No interface accepts an integer address or a borrowed
 * model pointer from Python.
 */
#include "driver.h"
#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

static PyTypeObject LibraryType = {PyVarObject_HEAD_INIT(NULL, 0)};
static PyTypeObject SessionType = {PyVarObject_HEAD_INIT(NULL, 0)};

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

int fc_available(Session *self)
{
    if (!self->state || self->busy || self->pending) {
        PyErr_SetString(PyExc_RuntimeError, self->state ?
                        "Simulation is already running" : "Simulation is closed");
        return 0;
    }
    return 1;
}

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

static void session_dealloc(Session *self)
{
    release_session(self);
    PyObject_Del(self);
}

static PyObject *session_close(Session *self, PyObject *unused)
{
    if (self->state && !fc_available(self)) return NULL;
    release_session(self);
    Py_RETURN_NONE;
}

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

/* Called in a Python finally block even if validation or execution failed. */
static PyObject *session_finish(Session *self, PyObject *commit)
{
    if (self->pending) {
        if (commit != Py_True) self->library->api->restore(self->state);
        self->pending = 0;
    }
    Py_RETURN_NONE;
}

static PyObject *enable_fast(Session *self, PyObject *flag)
{
    if (!fc_available(self)) return NULL;
    self->fast = flag == Py_True;
    Py_RETURN_NONE;
}

static PyObject *session_count(Session *self, void *unused)
{
    if (!fc_available(self)) return NULL;
    return PyLong_FromUnsignedLongLong(self->state->count);
}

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

static PyMethodDef library_methods[] = {
    {"pack", (PyCFunction)fc_pack, METH_VARARGS, NULL},
    {"run_cases", (PyCFunction)fc_run_cases, METH_VARARGS, NULL},
    {"create", (PyCFunction)new_session, METH_O, NULL},
    {NULL}
};

static PyMethodDef session_methods[] = {
    {"run_many", (PyCFunction)fc_run_many, METH_VARARGS, NULL},
    {"bind", (PyCFunction)fc_bind, METH_VARARGS, NULL},
    {"enable_fast", (PyCFunction)enable_fast, METH_O, NULL},
    {"begin", (PyCFunction)session_begin, METH_VARARGS, NULL},
    {"finish", (PyCFunction)session_finish, METH_O, NULL},
    {"snapshot", (PyCFunction)snapshot, METH_NOARGS, NULL},
    {"close", (PyCFunction)session_close, METH_NOARGS, NULL},
    {NULL}
};

static PyGetSetDef session_properties[] = {
    {"count", (getter)session_count, NULL, NULL, NULL},
    {NULL}
};

static PyMethodDef methods[] = {
    {"open_model", open_model, METH_VARARGS, NULL},
    {NULL}
};

static struct PyModuleDef driver_module = {
    PyModuleDef_HEAD_INIT, "_driver", NULL, -1, methods
};

PyMODINIT_FUNC PyInit__driver(void)
{
    LibraryType.tp_name = "pyfcstm_native.Library";
    LibraryType.tp_basicsize = sizeof(Library);
    LibraryType.tp_flags = Py_TPFLAGS_DEFAULT;
    LibraryType.tp_weaklistoffset = offsetof(Library, weakrefs);
    LibraryType.tp_methods = library_methods;
    LibraryType.tp_dealloc = (destructor)library_dealloc;
    SessionType.tp_name = "pyfcstm_native.Session";
    SessionType.tp_basicsize = sizeof(Session);
    SessionType.tp_flags = Py_TPFLAGS_DEFAULT;
    SessionType.tp_methods = session_methods;
    SessionType.tp_getset = session_properties;
    SessionType.tp_dealloc = (destructor)session_dealloc;
    if (PyType_Ready(&LibraryType) < 0 || PyType_Ready(&SessionType) < 0) return NULL;
    if (fc_init_packets() < 0 || fc_init_results() < 0 || fc_init_binding() < 0) return NULL;
    return PyModule_Create(&driver_module);
}
