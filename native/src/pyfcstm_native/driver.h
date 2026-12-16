#ifndef PYFCSTM_NATIVE_DRIVER_H
#define PYFCSTM_NATIVE_DRIVER_H

#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>
#include <string.h>
#include "model_api.h"

typedef struct {
    PyObject_HEAD
    PyObject *weakrefs;
    void *handle;
    const FCModel *api;
} Library;

typedef struct {
    PyObject_HEAD
    Library *library;
    FCState *state;
    FCValue *inputs;
    int pending;
    int busy;
    int fast;
} Session;

void *fc_array(size_t count, size_t width);
int fc_start_options(const FCModel *api, PyObject *data, FCStart *start,
                     FCValue *values, uint8_t *present);
int fc_row(const FCModel *api, PyObject *row, FCValue *values);
int fc_events(const FCModel *api, PyObject *items, int32_t *ids);
PyObject *fc_execution_error(const FCModel *api, FCState *state, int status);
int fc_available(Session *self);
int fc_init_binding(void);
int fc_init_packets(void);
int fc_init_results(void);
PyObject *fc_run_many(Session *session, PyObject *args);
PyObject *fc_run_cases(Library *library, PyObject *args);
PyObject *fc_pack(Library *library, PyObject *args);
PyObject *fc_bind(Session *session, PyObject *args);
PyObject *fc_values(const FCField *fields, size_t n, const void *base);

static inline FCValue fc_read(const void *base, FCField field)
{
    FCValue value;
    memcpy(&value, (const char *)base + field.offset, sizeof(value));
    return value;
}

static inline PyObject *fc_number(FCValue value, char type)
{
    return type == 'i' ? PyLong_FromLongLong(value.i) : PyFloat_FromDouble(value.d);
}

static inline int fc_store(FCValue *value, char kind, PyObject *number)
{
    if (kind == 'i') {
        if (!PyLong_CheckExact(number)) {
            PyErr_SetString(PyExc_TypeError, "Expected an int input");
            return -1;
        }
        value->i = PyLong_AsLongLong(number);
        return value->i == -1 && PyErr_Occurred() ? -1 : 0;
    }
    if (!PyFloat_CheckExact(number) && !PyLong_CheckExact(number)) {
        PyErr_SetString(PyExc_TypeError, "Expected a float or int input");
        return -1;
    }
    value->d = PyFloat_AsDouble(number);
    if (value->d == -1.0 && PyErr_Occurred()) return -1;
    if (!Py_IS_FINITE(value->d)) {
        PyErr_SetString(PyExc_ValueError, "Inputs must be finite");
        return -1;
    }
    return 0;
}
#endif
