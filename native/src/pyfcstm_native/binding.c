/**
 * @file
 * Feedback through a single METH_O call. The GIL stays held. The Python
 * wrapper has already resolved names and verified a permutation of inputs.
 */
#include "driver.h"

/**
 * Binding owned by the built-in function as its self argument.
 *
 * The session and most recent integer slot are strong references. Order
 * maps argument positions to model input columns. Selected points inside
 * the owned choices array, or is NULL for a tick without an event.
 */
typedef struct {
    PyObject_HEAD
    Session *session;
    FCField output;
    size_t *order;
    int32_t *choices;
    PyObject *last_slot;
    const int32_t *selected;
    Py_ssize_t ninputs, nchoices;
} Binding;

static PyTypeObject BindingType = {PyVarObject_HEAD_INIT(NULL, 0)};

/** Drop both references and release the two arrays, including after a failed bind. */
static void binding_dealloc(Binding *self)
{
    Py_DECREF(self->session);
    Py_XDECREF(self->last_slot);
    PyMem_Free(self->order);
    PyMem_Free(self->choices);
    PyObject_Del(self);
}

/**
 * Advance once using a borrowed tuple and return the selected scalar.
 *
 * Validate the whole row and optional event slot before touching model
 * state. A model error rolls back the tick. Boxing the return value takes
 * place after commit. An ended state keeps its last value.
 */
static PyObject *step(Binding *self, PyObject *row)
{
    Session *session = self->session;
    const FCModel *api;
    FCState *state = session->state;
    Py_ssize_t i;
    const int32_t *event = NULL;
    int status;
    if (!state || !session->fast || session->pending || session->busy) {
        PyErr_SetString(PyExc_RuntimeError, !state ? "Simulation is closed" :
                        "Bound step requires an idle session with history disabled");
        return NULL;
    }
    api = session->library->api;
    if (!PyTuple_CheckExact(row) ||
        PyTuple_GET_SIZE(row) != self->ninputs + (self->nchoices != 0)) {
        PyErr_SetString(PyExc_ValueError, "Expected one tuple matching the bound input columns");
        return NULL;
    }
    for (i = 0; i < self->ninputs; ++i) {
        size_t col = self->order[i];
        if (fc_store(session->inputs + col, api->inputs[col].type, PyTuple_GET_ITEM(row, i)) < 0)
            return NULL;
    }
    if (self->nchoices) {
        PyObject *slot = PyTuple_GET_ITEM(row, self->ninputs);
        /* Exact Python integers are immutable. Repeated choices, including
         * the common no-event slot, need no conversion or error lookup. */
        if (slot != self->last_slot) {
            Py_ssize_t id;
            if (!PyLong_CheckExact(slot)) {
                PyErr_SetString(PyExc_TypeError, "Expected an integer event slot");
                return NULL;
            }
            id = PyLong_AsSsize_t(slot);
            if (id == -1 && PyErr_Occurred()) return NULL;
            if (id < -1 || id >= self->nchoices) {
                PyErr_SetString(PyExc_ValueError, "Event slot outside the bound choices");
                return NULL;
            }
            Py_INCREF(slot);
            Py_XSETREF(self->last_slot, slot);
            self->selected = id < 0 ? NULL : self->choices + id;
        }
        event = self->selected;
    }
    if (!*state->ended) {
        status = api->advance(state, event, event != NULL, session->inputs, 0);
        if (status <= 0) return fc_execution_error(api, state, status);
    }
    return fc_number(fc_read(state->vars, self->output), self->output.type);
}

PyDoc_STRVAR(binding_doc,
    "Resolved input order, event choices and output for one live session.\n"
    "\n"
    "The bound callable owns this object. It retains the session even after\n"
    "the caller drops its original reference, until the callable is released.");

PyDoc_STRVAR(step_doc,
    "step($self, row, /)\n"
    "--\n"
    "\n"
    "Advance the bound session and return one persistent value.\n"
    "\n"
    ":param row: Exact tuple in the bound input order. When choices were\n"
    "    bound, append an integer slot or ``-1`` for no event.\n"
    ":type row: tuple\n"
    ":return: Selected scalar after committing the tick, or its final value\n"
    "    without advancing again if the model has already terminated.\n"
    ":rtype: int or float\n"
    ":raises RuntimeError: The session is closed, busy or fast calls are disabled.\n"
    ":raises TypeError: An input or event slot has the wrong numeric type.\n"
    ":raises ValueError: The row width, event slot or model expression is invalid.\n"
    ":raises OverflowError: A number or tick counter exceeds the native range.");

static PyMethodDef step_method = {"step", (PyCFunction)step, METH_O,
                                  step_doc};

/**
 * Resolve an output index, input permutation and event choices once.
 *
 * The new callable owns the binding and pins the session. The temporary
 * binding reference is dropped even when validation or allocation fails.
 */
PyObject *fc_bind(Session *session, PyObject *args)
{
    const FCModel *api;
    Binding *self;
    PyObject *order, *choices, *callable = NULL;
    Py_ssize_t i, output;
    if (!fc_available(session)) return NULL;
    if (!PyArg_ParseTuple(args, "nO!O!", &output, &PyTuple_Type, &order, &PyTuple_Type, &choices))
        return NULL;
    api = session->library->api;
    if (output < 0 || (size_t)output >= api->nvars || (size_t)PyTuple_GET_SIZE(order) != api->ninputs) {
        PyErr_SetString(PyExc_ValueError, "Invalid input or output selection");
        return NULL;
    }
    self = PyObject_New(Binding, &BindingType);
    if (!self) return NULL;
    Py_INCREF(session);
    self->session = session;
    self->last_slot = NULL;
    self->selected = NULL;
    self->output = api->vars[output];
    self->ninputs = PyTuple_GET_SIZE(order);
    self->nchoices = PyTuple_GET_SIZE(choices);
    self->order = fc_array(api->ninputs, sizeof(*self->order));
    self->choices = fc_array((size_t)self->nchoices, sizeof(*self->choices));
    if (!self->order || !self->choices) goto done;
    for (i = 0; i < self->ninputs; ++i) {
        size_t col = PyLong_AsSize_t(PyTuple_GET_ITEM(order, i));
        if (col >= api->ninputs) {
            PyErr_SetString(PyExc_ValueError, "Invalid input column");
            goto done;
        }
        self->order[i] = col;
    }
    if (fc_events(api, choices, self->choices) < 0) goto done;
    callable = PyCFunction_New(&step_method, (PyObject *)self);
done:
    Py_DECREF(self);
    return callable;
}

/** Ready the private binding type. Return 0 on success or -1 with a Python error. */
int fc_init_binding(void)
{
    BindingType.tp_name = "pyfcstm_native.Binding";
    BindingType.tp_doc = binding_doc;
    BindingType.tp_basicsize = sizeof(Binding);
    BindingType.tp_flags = Py_TPFLAGS_DEFAULT;
    BindingType.tp_dealloc = (destructor)binding_dealloc;
    return PyType_Ready(&BindingType);
}
