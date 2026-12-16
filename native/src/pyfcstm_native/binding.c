/* A built-in METH_O function keeps the hot path to one CPython call. */
#include "driver.h"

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

static void binding_dealloc(Binding *self)
{
    Py_DECREF(self->session);
    Py_XDECREF(self->last_slot);
    PyMem_Free(self->order);
    PyMem_Free(self->choices);
    PyObject_Del(self);
}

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

static PyMethodDef step_method = {"step", (PyCFunction)step, METH_O,
                                  "Advance one tuple of inputs and return one scalar."};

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

int fc_init_binding(void)
{
    BindingType.tp_name = "pyfcstm_native.Binding";
    BindingType.tp_basicsize = sizeof(Binding);
    BindingType.tp_flags = Py_TPFLAGS_DEFAULT;
    BindingType.tp_dealloc = (destructor)binding_dealloc;
    return PyType_Ready(&BindingType);
}
