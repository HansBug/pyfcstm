/* Inject failures into an instrumented test build only. The driver sources
 * and the extension distributed to users have no test entry points. */
#ifndef FC_TEST_INJECTION_H
#define FC_TEST_INJECTION_H
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdlib.h>
#include <stdint.h>
#ifdef _WIN32
#include <windows.h>
#endif

int test_allocation(void);
int test_raw_allocation(void);
Py_ssize_t test_size_limit(void);

/* The simulator's bounds checks can be exercised with ordinary-sized
 * arrays. CPython still uses the host's full-size allocator and lengths. */
#undef PY_SSIZE_T_MAX
#define PY_SSIZE_T_MAX test_size_limit()

static inline PyObject *test_new(PyTypeObject *type)
{
    if (test_allocation()) return NULL;
    return _PyObject_New(type);
}

static inline PyObject *test_build(const char *format, ...)
{
    PyObject *value;
    va_list args;
    if (test_allocation()) return NULL;
    va_start(args, format);
    value = Py_VaBuildValue(format, args);
    va_end(args);
    return value;
}

static inline int test_ready(PyTypeObject *type)
{
    if (test_allocation()) return -1;
    return PyType_Ready(type);
}

static inline void *test_malloc(size_t size)
{
    return test_raw_allocation() ? NULL : malloc(size);
}

static inline void *test_realloc(void *ptr, size_t size)
{
    return test_raw_allocation() ? NULL : realloc(ptr, size);
}

static inline void *test_calloc(size_t count, size_t width)
{
    return test_allocation() ? NULL : PyMem_Calloc(count, width);
}

static inline PyObject *test_tuple(Py_ssize_t n)
{
    return test_allocation() ? NULL : PyTuple_New(n);
}

static inline PyObject *test_number(double value)
{
    return test_allocation() ? NULL : PyFloat_FromDouble(value);
}

static inline PyObject *test_integer(long long value)
{
    return test_allocation() ? NULL : PyLong_FromLongLong(value);
}

static inline PyObject *test_bytes(const char *data, Py_ssize_t length)
{
    return test_allocation() ? NULL : PyBytes_FromStringAndSize(data, length);
}

#ifdef _WIN32
static inline wchar_t *test_wide(PyObject *value, Py_ssize_t *size)
{
    return test_allocation() ? NULL : PyUnicode_AsWideCharString(value, size);
}
#define PyUnicode_AsWideCharString test_wide
#endif

#undef PyObject_New
#undef Py_BuildValue
#define PyObject_New(type, tp) ((type *)test_new(tp))
#define Py_BuildValue test_build
#define PyType_Ready test_ready
#define PyMem_Calloc test_calloc
#define PyTuple_New test_tuple
#define PyFloat_FromDouble test_number
#define PyLong_FromLongLong test_integer
#define PyBytes_FromStringAndSize test_bytes
#define malloc test_malloc
#define realloc test_realloc
#endif
