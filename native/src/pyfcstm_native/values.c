/**
 * @file
 * Convert typed model values for both live sessions and packed replay.
 * All functions require the GIL. Conversion helpers return 0 on success
 * or -1 with a Python exception. Discard partial output on failure.
 */
#include "driver.h"

/**
 * Allocate a zeroed array after checking the byte count fits Py_ssize_t.
 *
 * @param count Number of elements. Empty arrays still own one addressable slot.
 * @param width Positive element size in bytes.
 * @return Storage owned by the caller, or NULL on overflow or allocation failure.
 *     Release a successful allocation with PyMem_Free.
 */
void *fc_array(size_t count, size_t width)
{
    void *data;
    if (count > (size_t)PY_SSIZE_T_MAX / width) {
        PyErr_SetString(PyExc_OverflowError, "Simulation data exceeds the addressable size");
        return NULL;
    }
    data = PyMem_Calloc(count ? count : 1, width);
    if (!data) PyErr_NoMemory();
    return data;
}

/**
 * Read an exact tuple in model declaration order.
 *
 * @param fields Array of n field descriptors.
 * @param n Required number of values in row.
 * @param row Borrowed tuple containing the Python scalars.
 * @param[out] values Caller-allocated array of n destination slots.
 * @param[out] mask Optional presence bytes. With a mask, None leaves a slot unset.
 * @return Zero on success or -1 for an invalid row or scalar.
 */
static int columns(const FCField *fields, size_t n, PyObject *row,
                   FCValue *values, uint8_t *mask)
{
    size_t i;
    if (!PyTuple_CheckExact(row) || (size_t)PyTuple_GET_SIZE(row) != n) {
        PyErr_SetString(PyExc_ValueError, "Wrong number of values for the model");
        return -1;
    }
    for (i = 0; i < n; ++i) {
        PyObject *value = PyTuple_GET_ITEM(row, i);
        if (mask) {
            mask[i] = value != Py_None;
            if (!mask[i]) continue;
        }
        if (fc_store(values + i, fields[i].type, value) < 0) return -1;
    }
    return 0;
}

/**
 * Decode a position and optional variable and parameter overrides.
 *
 * @param api Model declaring both field arrays.
 * @param data Borrowed tuple whose position string must outlive start.
 * @param[out] start Borrows the position and both arrays through model startup.
 * @param[out] values Storage for nvars + nparams scalars, variables first.
 * @param[out] present Matching presence bytes, zero for a model default.
 * @return Zero on success or -1 on invalid start data.
 */
int fc_start_options(const FCModel *api, PyObject *data, FCStart *start,
                     FCValue *values, uint8_t *present)
{
    PyObject *vars, *params;
    if (!PyArg_ParseTuple(data, "zOO", &start->position, &vars, &params)) return -1;
    start->vars = values;
    start->params = values + api->nvars;
    start->vars_present = present;
    start->params_present = present + api->nvars;
    if (columns(api->vars, api->nvars, vars, values, present) < 0) return -1;
    return columns(api->params, api->nparams, params, values + api->nvars,
                   present + api->nvars);
}

/** Require one scalar per input. Write api->ninputs slots or return -1 on error. */
int fc_row(const FCModel *api, PyObject *row, FCValue *values)
{
    return columns(api->inputs, api->ninputs, row, values, NULL);
}

/**
 * Copy a validated tuple of exact integer IDs into equally many caller-owned
 * slots. Return -1 for negative IDs, missing events or invalid types.
 */
int fc_events(const FCModel *api, PyObject *items, int32_t *ids)
{
    Py_ssize_t i;
    for (i = 0; i < PyTuple_GET_SIZE(items); ++i) {
        PyObject *item = PyTuple_GET_ITEM(items, i);
        if (PyLong_CheckExact(item)) {
            long id = PyLong_AsLong(item);
            if (id >= 0 && (size_t)id < api->nevents) {
                ids[i] = (int32_t)id;
                continue;
            }
        }
        PyErr_SetString(PyExc_ValueError, "Invalid model event ID");
        return -1;
    }
    return 0;
}

/**
 * Box n descriptors from a borrowed model block into a tuple in field order.
 * The tuple owns every boxed scalar, including during partial cleanup.
 */
PyObject *fc_values(const FCField *fields, size_t n, const void *base)
{
    size_t i;
    PyObject *values = PyTuple_New((Py_ssize_t)n);
    if (!values) return NULL;
    for (i = 0; i < n; ++i) {
        PyObject *item = fc_number(fc_read(base, fields[i]), fields[i].type);
        if (!item) {
            Py_DECREF(values);
            return NULL;
        }
        PyTuple_SET_ITEM(values, i, item);
    }
    return values;
}

/**
 * Translate a negative driver status or a zero model status to a Python error.
 *
 * Read the model diagnostic before the next mutation. The companion Python
 * module selects the public exception for model faults. Driver allocation
 * and counter failures use built-in exceptions directly.
 * @return Always NULL, propagating any import or exception construction failure.
 */
PyObject *fc_execution_error(const FCModel *api, FCState *state, int status)
{
    int32_t kind;
    const char *text;
    PyObject *module, *error;
    if (status == FC_NOMEM) return PyErr_NoMemory();
    if (status == FC_OVERFLOW) {
        PyErr_SetString(PyExc_OverflowError, "Simulation cycle counter exhausted");
        return NULL;
    }
    text = api->error(state, &kind);
    module = PyImport_ImportModule("pyfcstm.simulate.compiled.errors");
    if (!module) return NULL;
    error = PyObject_CallMethod(module, "_execution_error", "is", kind, text ? text : "");
    Py_DECREF(module);
    if (!error) return NULL;
    PyErr_SetObject((PyObject *)Py_TYPE(error), error);
    Py_DECREF(error);
    return NULL;
}
