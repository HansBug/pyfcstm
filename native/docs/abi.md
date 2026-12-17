# Private model ABI

The source of truth is
[model_api.h](https://github.com/HansBug/pyfcstm/blob/main/pyfcstm/simulate/compiled/assets/model_api.h).
The native sdist copies that header into its root. Both wheels use the
same release number. Version and ABI checks protect different boundaries.

1. `release_version()` reports the release compiled into the loaded Python
   extension. The factory rejects a missing or different release before
   resolving tools or writing the cache.
2. `open_model` loads a trusted image and resolves `pyfcstm_model_api`.
   The returned `FCModel` must have the expected ABI, exact table size,
   model key and layout digest. The model key includes the source bytes.
   The layout covers field order, types, states and event identities.
3. A replay packet carries a model owner. The driver checks its model key
   and continuous or independent operation before accessing any buffer.

## Memory and interruption

* The model allocates `FCState` and frees it with its own `destroy`.
  Fields are views into model-owned storage. The adapter owns the journal
  and controls its capacity. Never free memory across C runtime boundaries.
* `FCStart` borrows the initial position, values and presence masks for
  the duration of startup. A packet keeps the strings alive. Presence
  masks distinguish omitted defaults from explicit numeric zero.
* `Session.begin` stages an observed tick. `finish` commits or restores
  it. Pending and busy states prevent re-entry. A bound step validates the
  tuple before advancing and boxes the selected value after commit.
* Packets hold row-major inputs and per-row event ranges. Each case stores
  its start, prefix boundary and end. The batch loop runs bounded chunks
  without the GIL, then checks signals with the GIL held. A continuous
  session retains committed rows after an interrupt. An independent
  workspace is destroyed on exit.
* Result storage owns its copied error text, columns, deltas and transition
  data. Keep ownership valid after the library, source packet or session
  is released. Never retain pointers into a reset state.

## Changing the interface

Update the header, adapter and driver together. Bump `FC_MODEL_ABI` when
the table layout, signatures or interpretation change. Keep wheel version
pairing exact even for an unchanged ABI. Rebuild from the sdist and check
an incompatible image is rejected. Keep control-flow and expression tags
consistent with `compiled/errors.py`. The generated-code test in
`test/simulate/compiled/test_render.py` checks the C names and Python
decoder. Exercise both ordinary calls and recorded batch failures.

The loader checks compatibility after opening a library. It cannot
authenticate untrusted code. Never load an image supplied by another user.
