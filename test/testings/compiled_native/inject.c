/* Single-threaded control for one instrumented driver. Raw failures must
 * never call Python, including while replay is running without the GIL. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>

#ifdef _WIN32
#define PUBLIC __declspec(dllexport)
#else
#define PUBLIC __attribute__((visibility("default")))
#endif

static int countdown;
static Py_ssize_t ceiling = INTPTR_MAX;

PUBLIC void fail_after(int n) { countdown = n; }
PUBLIC void set_limit(Py_ssize_t n) { ceiling = n ? n : INTPTR_MAX; }
Py_ssize_t test_size_limit(void) { return ceiling; }

int test_raw_allocation(void)
{
    return countdown > 0 && --countdown == 0;
}

int test_allocation(void)
{
    if (!test_raw_allocation()) return 0;
    PyErr_NoMemory();
    return 1;
}

/* Exercise the same checked multiplication as the packet constructors. */
void *fc_table(size_t, size_t, size_t);
PUBLIC void oversized_table(void)
{
    fc_table(SIZE_MAX, 2, sizeof(double));
}
