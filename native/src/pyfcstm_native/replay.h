#ifndef PYFCSTM_NATIVE_REPLAY_H
#define PYFCSTM_NATIVE_REPLAY_H

#include "driver.h"

typedef struct {
    size_t begin, steps, end;
    FCStart start;
} Case;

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

enum { NOT_RUN, COMPLETED, ENDED, ERROR_RESULT };
enum { INIT_PHASE, PREFIX_PHASE, STEPS_PHASE };

typedef struct {
    size_t begin, prefix, steps;
    int status, phase;
    int32_t error_kind;
    char *error;
} Outcome;

/* An output owns its buffers and can outlive the packet, DLL and sessions. */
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

int fc_init_packets(void);
int fc_init_results(void);
Results *fc_results(const Packet *packet, PyObject *selection, int record, int transitions);
void *fc_table(size_t n, size_t columns, size_t width);

#endif
