/* Shared execution loop. A chunk never uses the Python C API while the GIL
 * is released. All Python objects backing its borrowed data stay referenced.
 */
#include "replay.h"

#define CHUNK_SIZE 8192

typedef struct {
    const FCModel *api;
    FCState *state;
    const Packet *packet;
    Results *out;
    size_t index;
    int stop;
} Run;

static int save_transitions(Run *run, size_t row)
{
    Results *out = run->out;
    const FCTaken *items = run->state->journal.items;
    size_t n = run->state->journal.size;
    size_t limit = (size_t)PY_SSIZE_T_MAX / sizeof(FCTaken);
    if (n > limit - out->size) return FC_NOMEM;
    if (out->size + n > out->capacity) {
        size_t next = out->capacity ? out->capacity : 64;
        FCTaken *grown;
        while (next < out->size + n) next = next > limit / 2 ? limit : 2 * next;
        grown = (FCTaken *)realloc(out->taken, next * sizeof(*grown));
        if (!grown) return FC_NOMEM;
        out->capacity = next;
        out->taken = grown;
    }
    out->offsets[row] = out->size;
    if (n) memcpy(out->taken + out->size, items, n * sizeof(*items));
    out->size += n;
    out->offsets[row + 1] = out->size;
    return 1;
}

static int observed(Run *run, const Case *item, size_t row, size_t end)
{
    const Packet *packet = run->packet;
    const FCModel *api = run->api;
    Results *out = run->out;
    size_t i;
    for (; row < end && !*run->state->ended; ++row) {
        size_t at = packet->offsets[row];
        int ok = api->advance(run->state, packet->events + at, packet->offsets[row + 1] - at,
                              packet->inputs + row * api->ninputs, out->offsets ? FC_OBSERVE : 0);
        if (ok <= 0) return ok;
        if (out->offsets && save_transitions(run, row) < 0) {
            api->restore(run->state);
            return FC_NOMEM;
        }
        if (out->deltas && row >= item->steps) {
            out->deltas[row] = (uint8_t)*run->state->delta;
            for (i = 0; i < out->width; ++i)
                out->columns[i * out->nrows + row] = fc_read(run->state->vars, out->fields[i]);
        }
    }
    return 1;
}

static int fail_case(Run *run, Outcome *result, int phase)
{
    const char *message = run->api->error(run->state, &result->error_kind);
    size_t length;
    if (!message) message = "";
    length = strlen(message) + 1;
    result->error = malloc(length);
    if (!result->error) return FC_NOMEM;
    memcpy(result->error, message, length);
    result->status = ERROR_RESULT;
    result->phase = phase;
    if (run->out->first_error < 0) run->out->first_error = (Py_ssize_t)run->index;
    return 1;
}

static int chunk(Run *run)
{
    const Packet *packet = run->packet;
    Results *out = run->out;
    const FCModel *api = run->api;
    FCState *state = run->state;
    size_t budget = CHUNK_SIZE;
    while (run->index < packet->count && budget) {
        const Case *item = packet->cases + run->index;
        Outcome *result = out->items + run->index;
        size_t i, row, end;
        uint64_t before;
        int ok;
        if (result->status == NOT_RUN) {
            result->begin = item->begin;
            if (packet->independent && !api->start(state, &item->start)) {
                if (fail_case(run, result, INIT_PHASE) < 0) return FC_NOMEM;
                goto next;
            }
            result->status = COMPLETED;
        }
        row = item->begin + result->prefix + result->steps;
        if (!*state->ended && row < item->end) {
            end = row + (item->end - row < budget ? item->end - row : budget);
            before = state->count;
            if (out->deltas || out->offsets) {
                ok = observed(run, item, row, end);
            } else {
                ok = api->replay(state, packet->events, packet->nevents ? packet->offsets : NULL,
                                 packet->inputs, row, end);
            }
            if (ok < 0) return ok;
            budget -= (size_t)(state->count - before);
            row += (size_t)(state->count - before);
            result->prefix = (row < item->steps ? row : item->steps) - item->begin;
            result->steps = row > item->steps ? row - item->steps : 0;
            if (!ok) {
                int phase = row < item->steps ? PREFIX_PHASE : STEPS_PHASE;
                if (fail_case(run, result, phase) < 0) return FC_NOMEM;
            } else if (row < item->end && !*state->ended) {
                return 1;
            }
        }
        if (*state->ended) result->status = ENDED;
        for (i = 0; i < out->width; ++i)
            out->last[run->index * out->width + i] = fc_read(state->vars, out->fields[i]);
next:
        ++run->index;
        if (run->stop && result->status == ERROR_RESULT) run->index = packet->count;
        /* Empty cases and early failures must also yield to signal handling. */
        if (budget) --budget;
    }
    return 1;
}

static PyObject *execute(Library *library, Session *session, PyObject *args)
{
    Run run;
    PyObject *selection;
    int record, transitions, status = 1;
    Packet *packet;
    if (!PyArg_ParseTuple(args, "O!O!ppp", &PacketType, &packet, &PyTuple_Type,
                          &selection, &record, &transitions, &run.stop)) return NULL;
    run.api = library->api;
    if (packet->independent != (session == NULL) ||
        strcmp(packet->owner->api->key, run.api->key)) {
        PyErr_SetString(PyExc_ValueError, "Input packet does not belong to this model or operation");
        return NULL;
    }
    run.packet = packet;
    run.index = 0;
    run.out = fc_results(packet, selection, record, transitions);
    if (!run.out) return NULL;
    run.state = session ? session->state : run.api->create();
    if (!run.state) {
        Py_DECREF(run.out);
        return PyErr_NoMemory();
    }
    while (run.index < packet->count) {
        Py_BEGIN_ALLOW_THREADS
        status = chunk(&run);
        Py_END_ALLOW_THREADS
        if (status < 0 || PyErr_CheckSignals() < 0) {
            if (status < 0) fc_execution_error(run.api, run.state, status);
            /* fc_results succeeded before entering the loop. Its deallocator
             * touches only the owned buffers and cannot call back into Python. */
            Py_DECREF(run.out);
            run.out = NULL;
            break;
        }
    }
    if (!session) run.api->destroy(run.state);
    return (PyObject *)run.out;
}

PyObject *fc_run_many(Session *session, PyObject *args)
{
    PyObject *result;
    if (!fc_available(session)) return NULL;
    session->busy = 1;
    result = execute(session->library, session, args);
    session->busy = 0;
    return result;
}

PyObject *fc_run_cases(Library *library, PyObject *args)
{
    return execute(library, NULL, args);
}
