/* Drive the actual generated adapter. Its machine remains the built-in
 * template and its relative ordering and transaction rules are unchanged. */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>

static int refuse;
static void *allocate(size_t n, size_t width) { return refuse ? NULL : calloc(n, width); }
static void *grow(void *data, size_t bytes) { return refuse ? NULL : realloc(data, bytes); }

#define calloc allocate
#define realloc grow
#include "model.c"

#define REQUIRE(test) do { if (!(test)) { fprintf(stderr, "failed at %d: %s\n", __LINE__, #test); return 1; } } while (0)

int main(void)
{
    const FCModel *api = pyfcstm_model_api();
    FCValue var[1] = {{0}}, param[1] = {{0}}, rows[3] = {{0}, {0}, {0}};
    uint8_t supply[1] = {1}, omit[1] = {0};
    FCStart cold = {NULL, var, param, omit, supply};
    FCStart hot = {"Root.Active", var, param, supply, supply};
    FCState *state;
    int32_t event = 0, kind;
    size_t offsets[4] = {0, 0, 1, 1};
    char text[128];
    FCJournal full = {NULL, SIZE_MAX, SIZE_MAX, 0};

    refuse = 1;
    REQUIRE(!api->create());
    refuse = 0;
    /* Independent allocations must preserve the replay alignment even
     * when adjacent sessions live and are destroyed in a different order. */
    FCState *sessions[16];
    for (size_t i = 0; i < 16; ++i) {
        sessions[i] = api->create();
        REQUIRE(sessions[i] && (uintptr_t)sessions[i] % 256 == 0);
        REQUIRE(api->start(sessions[i], &hot));
    }
    for (size_t i = 16; i; --i) api->destroy(sessions[i - 1]);
    state = api->create();
    REQUIRE(state && !api->start(state, &cold));
    REQUIRE(api->error(state, &kind) && kind == FC_DIVISION_BY_ZERO);
    cold.vars_present = supply;
    param[0].d = 2.0;
    REQUIRE(api->start(state, &cold));
    REQUIRE(api->position(state, text, sizeof(text)) > 0);
    rows[0].i = 1;
    rows[1].i = 1;
    refuse = 1;
    REQUIRE(api->advance(state, NULL, 0, rows, FC_OBSERVE) == FC_NOMEM);
    REQUIRE(!state->count);
    refuse = 0;
    REQUIRE(api->advance(state, NULL, 0, rows + 2, FC_OBSERVE) == 1);
    REQUIRE(*state->delta && state->count == 1);
    REQUIRE(api->advance(state, NULL, 0, rows, FC_OBSERVE) == 1);
    REQUIRE(state->journal.size == 1 && state->journal.items);
    api->restore(state);
    REQUIRE(!state->journal.size);
    REQUIRE(*state->delta && state->count == 1);
    REQUIRE(api->advance(state, NULL, 0, rows, 0) == 1);
    REQUIRE(api->advance(state, NULL, 0, rows + 2, 0) == 0);
    REQUIRE(api->replay(state, &event, NULL, rows, 0, 3) == 0);
    REQUIRE(state->count == 4 && !*state->ended);
    REQUIRE(api->replay(state, &event, offsets, rows, 0, 3) == 1);
    REQUIRE(*state->ended && state->count == 6);
    REQUIRE(!api->position(state, text, sizeof(text)));
    state->count = UINT64_MAX;
    REQUIRE(api->advance(state, NULL, 0, rows, 0) == FC_OVERFLOW);
    REQUIRE(api->replay(state, &event, NULL, rows, 0, 1) == FC_OVERFLOW);
    REQUIRE(api->start(state, &hot));
    REQUIRE(api->replay(state, &event, NULL, rows, 0, 1) == 1 && state->count == 1);
    REQUIRE(api->advance(state, &event, 1, rows, FC_OBSERVE) == 1 && *state->ended);
    REQUIRE(state->journal.size == 1 && state->journal.items);
    hot.position = "Unknown";
    REQUIRE(!api->start(state, &hot));
    api->destroy(state);

    fc_note(&full, 0, 0);
    REQUIRE(full.failed);
    fc_note(&full, 0, 0);
    full.size = full.capacity = full.failed = 0;
    for (size_t i = 0; i < 9; ++i) fc_note(&full, (int)i, 0);
    REQUIRE(full.size == 9 && full.items[8].transition == 8);
    free(full.items);
    return 0;
}
