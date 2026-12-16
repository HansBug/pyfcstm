/* Boundary responses from a deliberately fallible implementation of the
 * private generated model API. No Python objects or ownership transfer. */
#define FC_BUILD_MODEL
#include "model_api.h"
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define PUBLIC __declspec(dllexport)
#else
#define PUBLIC __attribute__((visibility("default")))
#endif

enum {
    NO_API = 1, ABI, SIZE, CREATE, INIT, BAD_POSITION, HUGE_POSITION,
    FAIL_STEP, COUNT_OVERFLOW, TOO_MANY_TRANSITIONS, MANY_TRANSITIONS
};
static int mode;
static FCValue variable = {0};
static const FCField field = {0, 'i'};
static FCTaken taken[100];

PUBLIC void set_mode(int value) { mode = value; }

static FCState *create(void)
{
    FCState *state;
    if (mode == CREATE) return NULL;
    state = calloc(1, sizeof(*state));
    if (state) {
        static const unsigned char active;
        static const int zero;
        state->vars = &variable;
        state->ended = &active;
        state->delta = state->has_inputs = state->started = &zero;
    }
    return state;
}

static void destroy(FCState *state) { free(state); }
static int start(FCState *state, const FCStart *options) { return mode != INIT; }

static int advance(FCState *state, const int32_t *ids, size_t n, const FCValue *values, uint32_t flags)
{
    if (mode == COUNT_OVERFLOW) return FC_OVERFLOW;
    if (mode == FAIL_STEP) return 0;
    state->count++;
    return 1;
}

static int replay(FCState *state, const int32_t *ids, const size_t *offsets,
                  const FCValue *values, size_t begin, size_t end)
{
    if (mode == FAIL_STEP) return 0;
    state->count += end - begin;
    return 1;
}

static void restore(FCState *state) { --state->count; }

static size_t position(FCState *state, char *buffer, size_t size)
{
    if (mode == BAD_POSITION) return 0;
    if (mode == HUGE_POSITION) return SIZE_MAX;
    if (size >= 2) memcpy(buffer, "A", 2);
    return 1;
}

static size_t observations(FCState *state, const FCTaken **items)
{
    *items = taken;
    if (mode == TOO_MANY_TRANSITIONS) return SIZE_MAX;
    return mode == MANY_TRANSITIONS ? 100 : 1;
}

static const char *error(FCState *state, int32_t *kind) { *kind = 0; return NULL; }

FC_MODEL_PUBLIC const FCModel *pyfcstm_model_api(void)
{
    static FCModel api = {
        FC_MODEL_ABI, sizeof(FCModel), "stub", "field", 1, 0, 0, 0,
        &field, NULL, NULL, create, destroy, start, advance, replay, restore,
        position, observations, error
    };
    if (mode == NO_API) return NULL;
    api.abi = mode == ABI ? 0 : FC_MODEL_ABI;
    api.size = mode == SIZE ? 0 : sizeof(FCModel);
    return &api;
}
