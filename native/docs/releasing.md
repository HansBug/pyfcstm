# Release both packages together

Use a single release version and a single release commit. Never publish
this extension separately. Both `pyfcstm[native]` and `pyfcstm[compiled]`
require `pyfcstm-native==V` when the main package is version `V`.
The standalone driver has no reverse dependency. Its sdist records
`VERSION` and copies the ABI header from that commit. Each installed
wheel reports the embedded version through `_driver.release_version()`.

## Before a release

1. Choose a fresh version for both projects with `python tools/bump_version.py X.Y.Z`
   and update the English and Chinese release notes. A previously published
   main wheel cannot gain new extras retroactively.
2. Run `python tools/bump_version.py --check` and
   `make release_pipeline_identity_check`. The latter exercises workflow
   drift, missing files, hash conflicts, partial uploads, yanked releases,
   delayed visibility and credential isolation without contacting PyPI.
3. Review **Release Test** at the intended commit. Verify the installed
   wheel tests and the `pyfcstm-release-rehearsal` artifact. The matrix
   in `tools/compiled_wheel_matrix.py` is authoritative. Currently nine
   jobs produce 97 platform wheels. The two sdists and main wheel bring
   the PyPI directory to 100 files. GitHub also receives three standalone
   archives, two manuals and the VS Code extension.
4. Verify the existing `PYPI_PASSWORD` secret is a valid PyPI API token
   with permission to upload both names. An existing token limited to the
   main project cannot do this. For a first upload the account must be
   allowed to create the driver project. The workflow can check presence
   and public file hashes without proving write scope. Never paste token
   values into build logs, issues or artifacts.

## What the tag workflow does

The [tag entry point](https://github.com/HansBug/pyfcstm/blob/main/.github/workflows/release.yml)
and [rehearsal](https://github.com/HansBug/pyfcstm/blob/main/.github/workflows/release_test.yml)
call the [same pipeline](https://github.com/HansBug/pyfcstm/blob/main/.github/workflows/release_pipeline.yml).
The tag must name the version in the resolved commit. Every platform
receives the same native source archive. The collector keeps directories
separate until it has checked identities, sizes, hashes, uniqueness and
the required interpreter, ABI and platform tags. All Python distributions
then enter one flat `pypi-dist`. Only the release receives the token.

* The release checks both projects' public PyPI JSON records and refuses
  unexpected filenames, yanked files and different SHA-256 values.
  An absent version can start a new upload. The GitHub release must still be a draft. Existing assets must match
  by filename and digest. Only missing assets are uploaded to the draft.
* One PyPA publish action receives `pypi-dist` and `PYPI_PASSWORD`.
  The action uploads individual files. PyPI provides no transaction
  for the set. `skip-existing` supports retries after the digest check.
* Before making the GitHub draft public the workflow compares its entire
  asset set and both PyPI inventories with the staged bytes. It allows
  up to two minutes of backoff for new index entries. A failure leaves
  the draft unpublished.

## Recover without rebuilding

| Observation | Action |
| --- | --- |
| No files reached PyPI | Resolve the reported token, tool or network problem. Keep the same tag and artifacts. |
| Some files are on PyPI, or the draft is incomplete | Select **Re-run failed jobs** on the original release run while artifacts are retained. The collector reuses the original bytes. |
| PyPI has all files and the final check timed out | Check both release JSON records, then retry failed jobs. Matching uploads are skipped. |
| Public release already exists | Stop. Verify the release manually. The draft guard refuses to edit a published release. |
| A hash differs, a file was yanked or original artifacts expired | Stop automated retries. Investigate the published bytes and the source commit. Use a fresh coordinated version if the original set cannot be reproduced. |

For a read-only PyPI comparison, extract the original Python distributions
into one flat directory and run the following from the matching checkout.

```sh
python -I tools/release_distributions.py preflight vX.Y.Z --dist original-dist
```

This reads the public registry without a token and never uploads a file.
Keep the original workflow URL, commit, tag and SHA-256 list. Rebuilding
a wheel can change its bytes even at the same commit. PyPI
[does not allow filename reuse](https://docs.pypi.org/publishing/troubleshooting/).
Deleting a file does not release its name.
