/**
 * @file
 * Copy completed cases to Python on demand. All functions require the GIL.
 * The caller may release the packet, state and library before decoding.
 */
#include "replay.h"

static PyTypeObject ResultType = {PyVarObject_HEAD_INIT(NULL, 0)};

/**
 * Free diagnostics and the transition vector with the C allocator, then
 * release the fixed PyMem arrays. Handles partial construction and interruption.
 */
static void results_dealloc(Results *self)
{
    size_t i;
    if (self->first_error >= 0) {
        for (i = (size_t)self->first_error; i < self->count; ++i)
            free(self->items[i].error);
    }
    free(self->taken);
    PyMem_Free(self->items);
    PyMem_Free(self->fields);
    PyMem_Free(self->last);
    PyMem_Free(self->columns);
    PyMem_Free(self->deltas);
    PyMem_Free(self->offsets);
    PyObject_Del(self);
}

/**
 * Allocate result storage before the first GIL-free chunk.
 *
 * @param packet Borrowed input supplying sizes and model descriptors.
 * @param selection Tuple of persistent variable indices in requested order.
 * @param record Allocate per-step columns and delta bytes when nonzero.
 * @param transitions Allocate row boundaries for the transition journal when nonzero.
 * @return New results with copied descriptors, or NULL on selection or sizing failure.
 */
Results *fc_results(const Packet *packet, PyObject *selection, int record, int transitions)
{
    const FCModel *api = packet->owner->api;
    size_t i;
    Results *out = PyObject_New(Results, &ResultType);
    if (!out) return NULL;
    memset(&out->items, 0, sizeof(Results) - offsetof(Results, items));
    out->count = packet->count;
    out->first_error = -1;
    out->nrows = packet->nrows;
    out->width = (size_t)PyTuple_GET_SIZE(selection);
    out->fields = fc_array(out->width, sizeof(FCField));
    out->items = fc_array(out->count, sizeof(Outcome));
    out->last = fc_table(out->count, out->width, sizeof(FCValue));
    if (!out->items || !out->fields || !out->last) goto fail;
    for (i = 0; i < out->width; ++i) {
        size_t slot = PyLong_AsSize_t(PyTuple_GET_ITEM(selection, i));
        if (slot >= api->nvars) {
            PyErr_SetString(PyExc_ValueError, "Invalid observation column");
            goto fail;
        }
        out->fields[i] = api->vars[slot];
    }
    if (record) {
        out->columns = fc_table(out->nrows, out->width, sizeof(FCValue));
        out->deltas = fc_array(out->nrows, 1);
        if (!out->columns || !out->deltas) goto fail;
    }
    if (transitions) {
        out->offsets = fc_array(out->nrows + 1, sizeof(size_t));
        if (!out->offsets) goto fail;
    }
    return out;
fail:
    Py_DECREF(out);
    return NULL;
}

/**
 * Return the last committed values at a checked case index, or None for
 * an unstarted case or failed initialization.
 */
static PyObject *last_values(Results *self, size_t index)
{
    Outcome *item = self->items + index;
    size_t i;
    PyObject *values;
    if (item->status == NOT_RUN || (item->status == ERROR_RESULT && item->phase == INIT_PHASE))
        Py_RETURN_NONE;
    values = PyTuple_New((Py_ssize_t)self->width);
    if (!values) return NULL;
    for (i = 0; i < self->width; ++i) {
        PyObject *value = fc_number(self->last[index * self->width + i], self->fields[i].type);
        if (!value) {
            Py_DECREF(values);
            return NULL;
        }
        PyTuple_SET_ITEM(values, i, value);
    }
    return values;
}

/**
 * Copy recorded steps, excluding the prefix, into one native-endian bytes
 * object per field. Return None when the caller only requested final values.
 */
static PyObject *columns(Results *self, Outcome *item)
{
    size_t i;
    PyObject *values;
    if (!self->columns) Py_RETURN_NONE;
    values = PyTuple_New((Py_ssize_t)self->width);
    if (!values) return NULL;
    for (i = 0; i < self->width; ++i) {
        const FCValue *data = self->columns + i * self->nrows + item->begin + item->prefix;
        PyObject *value = PyBytes_FromStringAndSize((const char *)data,
                                                    (Py_ssize_t)(item->steps * sizeof(FCValue)));
        if (!value) {
            Py_DECREF(values);
            return NULL;
        }
        PyTuple_SET_ITEM(values, i, value);
    }
    return values;
}

/**
 * Copy per-tick transition and event pairs for committed prefix and step rows.
 * Return None if transition recording was disabled.
 */
static PyObject *transitions(Results *self, Outcome *item)
{
    size_t i, j, n = item->prefix + item->steps;
    PyObject *rows;
    if (!self->offsets) Py_RETURN_NONE;
    rows = PyTuple_New((Py_ssize_t)n);
    if (!rows) return NULL;
    for (i = 0; i < n; ++i) {
        size_t start = self->offsets[item->begin + i];
        size_t end = self->offsets[item->begin + i + 1];
        PyObject *entries = PyTuple_New((Py_ssize_t)(end - start));
        if (!entries) goto fail;
        PyTuple_SET_ITEM(rows, i, entries);
        for (j = start; j < end; ++j) {
            FCTaken taken = self->taken[j];
            PyObject *entry = Py_BuildValue("(ii)", taken.transition, taken.event);
            if (!entry) goto fail;
            PyTuple_SET_ITEM(entries, j - start, entry);
        }
    }
    return rows;
fail:
    Py_DECREF(rows);
    return NULL;
}

/**
 * Decode one nonnegative case index into the tuple documented by Results.item.
 *
 * All returned values are copies. A conversion failure leaves the original
 * results intact and releases the partial tuple and its components.
 */
static PyObject *get_result(Results *self, PyObject *key)
{
    Py_ssize_t index = PyNumber_AsSsize_t(key, PyExc_IndexError);
    Outcome *item;
    PyObject *last, *data, *trace, *result = NULL;
    if (index == -1 && PyErr_Occurred()) return NULL;
    if (index < 0 || (size_t)index >= self->count) {
        PyErr_SetString(PyExc_IndexError, "Case index out of range");
        return NULL;
    }
    item = self->items + index;
    last = last_values(self, (size_t)index);
    data = last ? columns(self, item) : NULL;
    trace = data ? transitions(self, item) : NULL;
    if (trace) {
        const char *deltas = self->deltas ?
            (const char *)(self->deltas + item->begin + item->prefix) : "";
        result = Py_BuildValue("(innOOy#Oiiz)", item->status, (Py_ssize_t)item->prefix,
                               (Py_ssize_t)item->steps, last, data, deltas,
                               self->deltas ? (Py_ssize_t)item->steps : (Py_ssize_t)0, trace,
                               item->phase, item->error_kind, item->error);
    }
    Py_XDECREF(last);
    Py_XDECREF(data);
    Py_XDECREF(trace);
    return result;
}

/** Box the first failing case index, or -1 if no case failed. */
static PyObject *first_error(Results *self, void *unused)
{
    return PyLong_FromSsize_t(self->first_error);
}

PyDoc_STRVAR(results_doc,
    "Input-order replay results with independently owned storage.\n"
    "\n"
    "A result can outlive its session, input packet and model library.\n"
    ":meth:`item` materializes Python values for just one case at a time.");

PyDoc_STRVAR(item_doc,
    "item($self, index, /)\n"
    "--\n"
    "\n"
    "Materialize one case, including the lengths actually committed.\n"
    "\n"
    ":param index: Nonnegative zero-based case index.\n"
    ":type index: int\n"
    ":return: Status, prefix length, test length, last values, columns,\n"
    "    Delta bytes, transitions, error phase, error kind and error message.\n"
    "    Status codes 0 through 3 indicate unstarted, completed, ended and\n"
    "    failed. Phase codes 0 through 2 denote initialization, prefix and\n"
    "    test steps. Read the phase and kind only when a message is present.\n"
    ":rtype: tuple\n"
    ":raises TypeError: The index does not implement the integer protocol.\n"
    ":raises IndexError: The index lies outside the batch.");

PyDoc_STRVAR(first_error_doc,
    "Index of the first failed case, or ``-1`` if none failed.\n"
    "\n"
    ":type: int");

static PyMethodDef methods[] = {
    {"item", (PyCFunction)get_result, METH_O, item_doc},
    {NULL}
};

static PyGetSetDef properties[] = {
    {"first_error", (getter)first_error, NULL, first_error_doc, NULL},
    {NULL}
};

/** Ready the results type. Return 0 on success or -1 with a Python error. */
int fc_init_results(void)
{
    ResultType.tp_name = "pyfcstm_native.Results";
    ResultType.tp_doc = results_doc;
    ResultType.tp_basicsize = sizeof(Results);
    ResultType.tp_flags = Py_TPFLAGS_DEFAULT;
    ResultType.tp_methods = methods;
    ResultType.tp_getset = properties;
    ResultType.tp_dealloc = (destructor)results_dealloc;
    return PyType_Ready(&ResultType);
}
