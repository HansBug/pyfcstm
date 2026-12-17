/**
 * @file
 * Build immutable inputs under the GIL. Validate all case boundaries before
 * sizing buffers, then convert each scalar once for reuse across runs.
 */
#include "replay.h"

PyTypeObject PacketType = {PyVarObject_HEAD_INIT(NULL, 0)};

/**
 * Allocate a zeroed n by columns table of width-byte elements.
 * Check the element product before fc_array checks its byte size. Return
 * NULL on failure. The caller releases the result with PyMem_Free.
 */
void *fc_table(size_t n, size_t columns, size_t width)
{
    if (columns && n > (size_t)PY_SSIZE_T_MAX / columns) {
        PyErr_SetString(PyExc_OverflowError, "Simulation table is too large");
        return NULL;
    }
    return fc_array(n * columns, width);
}

/** Release the pinned model, start tuples and all fully or partly built arrays. */
static void packet_dealloc(Packet *self)
{
    Py_DECREF(self->owner);
    Py_XDECREF(self->starts);
    PyMem_Free(self->cases);
    PyMem_Free(self->inputs);
    PyMem_Free(self->initial);
    PyMem_Free(self->present);
    PyMem_Free(self->events);
    PyMem_Free(self->offsets);
    PyObject_Del(self);
}

/**
 * Validate borrowed case tuples and populate row boundaries and event counts.
 *
 * The packet keeps each start tuple alive for its UTF-8 position pointer.
 * @return Zero on success or -1 with an invalid shape or overflow error.
 *     The caller owns the partial packet on every exit.
 */
static int dimensions(Packet *self, PyObject *data)
{
    size_t i, j;
    for (i = 0; i < self->count; ++i) {
        PyObject *start, *rows;
        Case *item = self->cases + i;
        Py_ssize_t prefix;
        if (!PyArg_ParseTuple(PyTuple_GET_ITEM(data, i), "OnO!", &start, &prefix,
                              &PyTuple_Type, &rows)) return -1;
        if (prefix < 0 || prefix > PyTuple_GET_SIZE(rows) ||
            (self->independent ? !PyTuple_Check(start) : (prefix != 0 || start != Py_None))) {
            PyErr_SetString(PyExc_ValueError, "Invalid case boundary or start");
            return -1;
        }
        Py_INCREF(start);
        PyTuple_SET_ITEM(self->starts, (Py_ssize_t)i, start);
        item->begin = self->nrows;
        if ((size_t)PyTuple_GET_SIZE(rows) > (size_t)PY_SSIZE_T_MAX - self->nrows)
            goto too_large;
        self->nrows += (size_t)PyTuple_GET_SIZE(rows);
        item->steps = item->begin + (size_t)prefix;
        item->end = self->nrows;
        for (j = 0; j < (size_t)PyTuple_GET_SIZE(rows); ++j) {
            PyObject *row = PyTuple_GET_ITEM(rows, j);
            size_t width;
            if (!PyTuple_CheckExact(row) || PyTuple_GET_SIZE(row) != 2 ||
                !PyTuple_CheckExact(PyTuple_GET_ITEM(row, 1))) {
                PyErr_SetString(PyExc_ValueError, "Expected input and event tuples");
                return -1;
            }
            width = (size_t)PyTuple_GET_SIZE(PyTuple_GET_ITEM(row, 1));
            if (width > (size_t)PY_SSIZE_T_MAX - self->nevents) goto too_large;
            self->nevents += width;
        }
    }
    return 0;
too_large:
    PyErr_SetString(PyExc_OverflowError, "Too many rows or events");
    return -1;
}

/**
 * Use the sizes from dimensions to allocate and fill the packet's arrays.
 *
 * The input tuple stays unchanged between passes. Event offsets partition
 * one contiguous ID stream. Return 0 on success or -1 with a Python error.
 * The packet owns all allocations immediately, including on failure.
 */
static int fill(Packet *self, PyObject *data)
{
    const FCModel *api = self->owner->api;
    size_t stride = api->nvars + api->nparams;
    size_t i, j, offset = 0;
    self->initial = fc_table(self->count, stride, sizeof(FCValue));
    self->present = fc_table(self->count, stride, 1);
    self->inputs = fc_table(self->nrows, api->ninputs, sizeof(FCValue));
    self->offsets = fc_array(self->nrows + 1, sizeof(size_t));
    self->events = fc_array(self->nevents, sizeof(int32_t));
    if (!self->initial || !self->present || !self->inputs || !self->offsets || !self->events)
        return -1;
    for (i = 0; i < self->count; ++i) {
        Case *item = self->cases + i;
        PyObject *rows = PyTuple_GET_ITEM(PyTuple_GET_ITEM(data, i), 2);
        if (self->independent && fc_start_options(
                api, PyTuple_GET_ITEM(self->starts, i), &item->start,
                self->initial + i * stride, self->present + i * stride) < 0)
            return -1;
        for (j = item->begin; j < item->end; ++j) {
            PyObject *row = PyTuple_GET_ITEM(rows, j - item->begin);
            PyObject *events = PyTuple_GET_ITEM(row, 1);
            if (fc_row(api, PyTuple_GET_ITEM(row, 0), self->inputs + j * api->ninputs) < 0 ||
                fc_events(api, events, self->events + offset) < 0) return -1;
            offset += (size_t)PyTuple_GET_SIZE(events);
            self->offsets[j + 1] = offset;
        }
    }
    return 0;
}

/**
 * Pack the borrowed case sequence and independence flag for a specific library.
 *
 * A continuous run has exactly one segment and uses the live session's
 * state. Return an immutable packet or release all partial data on failure.
 */
PyObject *fc_pack(Library *library, PyObject *args)
{
    Packet *self;
    PyObject *data;
    int independent;
    if (!PyArg_ParseTuple(args, "O!p", &PyTuple_Type, &data, &independent)) return NULL;
    if (!independent && PyTuple_GET_SIZE(data) != 1) {
        PyErr_SetString(PyExc_ValueError, "A continuous run needs exactly one segment");
        return NULL;
    }
    self = PyObject_New(Packet, &PacketType);
    if (!self) return NULL;
    memset(&self->owner, 0, sizeof(Packet) - offsetof(Packet, owner));
    Py_INCREF(library);
    self->owner = library;
    self->independent = independent;
    self->count = (size_t)PyTuple_GET_SIZE(data);
    self->starts = PyTuple_New((Py_ssize_t)self->count);
    self->cases = fc_array(self->count, sizeof(Case));
    if (!self->starts || !self->cases || dimensions(self, data) < 0 || fill(self, data) < 0) {
        Py_DECREF(self);
        return NULL;
    }
    return (PyObject *)self;
}

PyDoc_STRVAR(packet_doc,
    "Read-only input storage created by :meth:`Library.pack`.\n"
    "\n"
    "The packet holds a model reference, case boundaries, initial states,\n"
    "typed input rows and event offsets. Replaying it never resamples the\n"
    "caller or mutates the packed input.");

/** Ready the packet type. Return 0 on success or -1 with a Python error. */
int fc_init_packets(void)
{
    PacketType.tp_name = "pyfcstm_native.Packet";
    PacketType.tp_doc = packet_doc;
    PacketType.tp_basicsize = sizeof(Packet);
    PacketType.tp_flags = Py_TPFLAGS_DEFAULT;
    PacketType.tp_dealloc = (destructor)packet_dealloc;
    return PyType_Ready(&PacketType);
}
