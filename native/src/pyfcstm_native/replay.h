/**
 * @file
 * Packed input and observation layouts shared across replay chunks.
 *
 * All row ranges are half-open. The GIL protects construction and Python
 * access. During replay a packet is immutable and each run has exclusive
 * access to its result buffers.
 */
#ifndef PYFCSTM_NATIVE_REPLAY_H
#define PYFCSTM_NATIVE_REPLAY_H

#include "driver.h"

/**
 * Rows [begin, steps) prepare the state. Rows [steps, end) are recorded.
 * For independent cases, start borrows buffers and a position from Packet.
 */
typedef struct {
    size_t begin, steps, end;
    FCStart start;
} Case;

/**
 * One continuous segment or a sequence of independent cases.
 *
 * The owner and starts tuple keep the model and UTF-8 positions alive.
 * Case-major initial values and presence masks store variables followed
 * by parameters. Inputs are row-major. Each row r consumes event IDs in
 * [offsets[r], offsets[r + 1]). The final offset equals nevents.
 */
typedef struct {
    PyObject_HEAD
    Library *owner;
    PyObject *starts;
    size_t count, nrows, nevents;
    int independent;
    Case *cases;
    FCValue *initial, *inputs;
    uint8_t *present;
    size_t *offsets;
    int32_t *events;
} Packet;

extern PyTypeObject PacketType;

/** Case status codes mirrored by the Python batch reader. Zero marks an untouched case. */
enum { NOT_RUN, COMPLETED, ENDED, ERROR_RESULT };
/** Failure location, valid only for ERROR_RESULT. */
enum { INIT_PHASE, PREFIX_PHASE, STEPS_PHASE };

/**
 * A case's first row and its committed prefix and step counts.
 * The error string is a private malloc copy that survives a state reset.
 */
typedef struct {
    size_t begin, prefix, steps;
    int status, phase;
    int32_t error_kind;
    char *error;
} Outcome;

/**
 * Self-contained results may outlive the packet, session and model library.
 *
 * Each case has a row of last values. Optional observation columns use
 * field * nrows + row. Deltas and numeric observations omit the prefix
 * when read. Transition offsets include prefix rows. The first failing
 * index is -1 until an error is recorded. Only the transition vector and
 * per-case errors grow without the GIL and require free instead of PyMem_Free.
 */
typedef struct {
    PyObject_HEAD
    Outcome *items;
    size_t count, width, nrows;
    Py_ssize_t first_error;
    FCField *fields;
    FCValue *last, *columns;
    uint8_t *deltas;
    size_t *offsets;
    FCTaken *taken;
    size_t size, capacity;
} Results;

Results *fc_results(const Packet *packet, PyObject *selection, int record, int transitions);
void *fc_table(size_t n, size_t columns, size_t width);

#endif
