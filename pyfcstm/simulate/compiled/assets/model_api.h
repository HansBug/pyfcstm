/* Private ABI between a generated model and its CPython driver.
 * All pointees are borrowed for the duration of a call. The model owns
 * FCState and its views until destroy. No CRT resources cross the boundary.
 */
#ifndef PYFCSTM_MODEL_API_H
#define PYFCSTM_MODEL_API_H

#include <stddef.h>
#include <stdint.h>

/* Enum values do not rewrite fields with the same name in a generated model. */
enum { FC_MODEL_ABI = 3, FC_OBSERVE = 1, FC_NOMEM = -1, FC_OVERFLOW = -2 };

/* Lower values are reserved for the C kernel's control-flow errors. */
enum {
    FC_DIVISION_BY_ZERO = 16, FC_MODULO_BY_ZERO, FC_ZERO_NEGATIVE_POWER,
    FC_COMPLEX_RESULT, FC_INVALID_OPERAND, FC_NEGATIVE_SHIFT_COUNT,
    FC_MATH_DOMAIN, FC_OVERFLOW_ERROR, FC_WRITEBACK_NON_FINITE,
    FC_WRITEBACK_NON_INTEGRAL
};

typedef union { int64_t i; double d; } FCValue;
typedef struct { size_t offset; char type; } FCField;
typedef struct { int32_t transition, event; } FCTaken;

/* Owned by the generated model. A driver may read the committed entries
 * until the next operation on this state. Only the model resizes them. */
typedef struct {
    FCTaken *items;
    size_t size, capacity;
    int failed;
} FCJournal;

typedef struct {
    const char *position;
    const FCValue *vars, *params;
    const uint8_t *vars_present, *params_present;
} FCStart;

typedef struct {
    const void *vars, *params, *inputs;
    uint64_t count;
    /* Views into the template state, valid for the same lifetime as vars. */
    const unsigned char *ended;
    const int *delta, *has_inputs, *started;
    FCJournal journal;
} FCState;

typedef struct {
    uint32_t abi, size;
    const char *key, *layout;
    size_t nvars, nparams, ninputs, nevents;
    const FCField *vars, *params, *inputs;

    FCState *(*create)(void);
    void (*destroy)(FCState *);
    int (*start)(FCState *, const FCStart *);
    /* Returns 1 on success, 0 for a model error, negative for driver errors. */
    int (*advance)(FCState *, const int32_t *, size_t, const FCValue *, uint32_t);
    int (*replay)(FCState *, const int32_t *, const size_t *, const FCValue *, size_t, size_t);
    /* A successful observed step can be undone until the next advance. */
    void (*restore)(FCState *);
    size_t (*position)(FCState *, char *, size_t);
    const char *(*error)(FCState *, int32_t *);
} FCModel;

typedef const FCModel *(*FCLoadModel)(void);
/* MSVC requires the prototype and definition to use identical linkage.
 * The driver resolves this symbol at runtime and never exports it. */
#if defined(_WIN32) && defined(FC_BUILD_MODEL)
#define FC_MODEL_PUBLIC() __declspec(dllexport)
#elif defined(FC_BUILD_MODEL)
#define FC_MODEL_PUBLIC() __attribute__((visibility("default")))
#else
#define FC_MODEL_PUBLIC()
#endif
FC_MODEL_PUBLIC() const FCModel *pyfcstm_model_api(void);

#endif
