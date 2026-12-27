"""Minimum event id for consecutive, unguarded transitions in declaration order."""


def first_event(count):
    """Reduce priority and validation together. Replay invalid packets for the first diagnostic."""
    power = not count & (count - 1)
    combine = "largest |= id;" if power else "if (id > largest) largest = id;"
    return """static int @P@normalize_events(
    @M@ *machine, const @M@EventId *event_ids, size_t event_count, @T@EventSet *out)
{
    size_t i;
    int best = @MM@_EVENT_COUNT;
    if (event_ids == NULL && event_count != 0u) {
        @P@set_error(machine, "event_ids must be NULL when event_count is zero only.");
        return @MM@_FAILURE;
    }
    out->count = event_count;
#if !defined(__OPTIMIZE_SIZE__) && !defined(__ARM_ARCH) && !defined(PYFCSTM_SMALL_PACKETS)
    if (event_count >= 8u) {
        unsigned int largest = 0u;
        int even = best, odd = best;
        size_t limit = event_count - event_count % 2u;
        for (i = 0; i < limit; i += 2u) {
            int a = event_ids[i], b = event_ids[i+1u];
            unsigned int id = (unsigned int)a;
            @CHECK@
            id = (unsigned int)b;
            @CHECK@
            if (a < even) even = a;
            if (b < odd) odd = b;
        }
        best = even < odd ? even : odd;
        if (i < event_count) {
            int value = event_ids[i];
            unsigned int id = (unsigned int)value;
            @CHECK@
            if (value < best) best = value;
        }
        if (largest < (unsigned int)@MM@_EVENT_COUNT) {
            out->ids[0] = best;
            return @MM@_SUCCESS;
        }
    }
#endif
    for (i = 0u; i < event_count; ++i) {
        int id = event_ids[i];
        if (!@P@event_id_is_valid(id)) {
            @P@set_error(machine, "Invalid event id: %d", id);
            return @MM@_FAILURE;
        }
        if (id < best) best = id;
    }
    out->ids[0] = event_count ? best : -1;
    return @MM@_SUCCESS;
}
""".replace("@CHECK@", combine)
