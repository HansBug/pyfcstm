"""Exercise publication and retry decisions without credentials, network or real uploads."""

import hashlib
import io
import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import release_distributions as release


class PublicationTests(unittest.TestCase):
    """Duplicates are safe only when both the filename and contents match."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.assets, self.dist = self.root / "assets", self.root / "dist"
        self.assets.mkdir()
        self.dist.mkdir()
        self.names = ("pyfcstm-1.2.3.tar.gz", "pyfcstm-1.2.3-py3-none-any.whl",
                      "pyfcstm_native-1.2.3.tar.gz", "pyfcstm_native-1.2.3-cp311-cp311-win_amd64.whl")
        for name in self.names:
            (self.assets / name).write_bytes(b"ok")
            (self.dist / name).write_bytes(b"ok")
        self.digest = hashlib.sha256(b"ok").hexdigest()
        self.projects = release.distributions(self.dist, "v1.2.3")

    def test_single_directory(self):
        self.assertEqual(set(self.projects), {"pyfcstm", "pyfcstm-native"})
        self.assertEqual(set(self.projects["pyfcstm-native"]), set(self.names[2:]))
        for extra in ("other.whl", "pyfcstm_native-2.0.tar.gz", "manual.pdf"):
            path = self.dist / extra
            path.touch()
            with self.assertRaises(ValueError):
                release.distributions(self.dist, "v1.2.3")
            path.unlink()
        for name in self.names:
            (self.dist / name).unlink()
            with self.assertRaises(ValueError):
                release.distributions(self.dist, "v1.2.3")
            (self.dist / name).write_bytes(b"ok")

    def test_draft_recovery(self):
        draft = {"isDraft": True, "assets": [{"name": self.names[0], "digest": "sha256:" + self.digest}]}
        pending = self.root / "pending"
        release.draft_assets(self.assets, draft, pending)
        self.assertEqual({p.name for p in pending.iterdir()}, set(self.names[1:]))
        with self.assertRaises(ValueError):
            release.draft_assets(self.assets, draft)
        draft["assets"].extend({"name": name, "digest": "sha256:" + self.digest} for name in self.names[1:])
        release.draft_assets(self.assets, draft)
        draft["isDraft"] = False
        with self.assertRaises(ValueError):
            release.draft_assets(self.assets, draft)
        draft["isDraft"] = True
        for invalid in (None, "sha256:wrong"):
            draft["assets"][0]["digest"] = invalid
            with self.assertRaises(ValueError):
                release.draft_assets(self.assets, draft, self.root / "retry")

    def test_registry_lookup(self):
        entry = {"filename": self.names[0], "digests": {"sha256": self.digest}}
        with patch.object(release, "urlopen", return_value=io.BytesIO(json.dumps({"urls": [entry]}).encode())) as get:
            self.assertEqual(release.published("pyfcstm", "1.2.3"), {self.names[0]: self.digest})
            get.assert_called_once_with("https://pypi.org/pypi/pyfcstm/1.2.3/json", timeout=30)
        with patch.object(release, "urlopen", return_value=io.BytesIO(b'{"urls":[{"yanked":true}]}')):
            with self.assertRaises(ValueError):
                release.published("pyfcstm", "1.2.3")
        for code in (404, 403):
            response = io.BytesIO()
            with patch.object(release, "urlopen", side_effect=HTTPError("url", code, "", {}, response)):
                if code == 404:
                    self.assertEqual(release.published("pyfcstm-native", "1.2.3"), {})
                else:
                    with self.assertRaises(HTTPError):
                        release.published("pyfcstm-native", "1.2.3")
            self.assertTrue(response.closed)

    def test_resume_partial_upload_and_confirm_both(self):
        main = self.projects["pyfcstm"]
        with patch.object(release, "published", side_effect=[main, {}]):
            release.registry(self.projects, "1.2.3", confirm=False)
        with patch.object(release, "published", side_effect=[main, {}, main, self.projects["pyfcstm-native"]]):
            with patch.object(release.time, "sleep") as sleep:
                release.registry(self.projects, "1.2.3", confirm=True)
                sleep.assert_called_once()
        for conflict in ({self.names[0]: "bad"}, {"other": self.digest}):
            with patch.object(release, "published", return_value=conflict):
                with self.assertRaises(ValueError):
                    release.registry(self.projects, "1.2.3", confirm=False)
        with patch.object(release, "published", return_value={}), patch.object(release.time, "sleep"):
            with self.assertRaises(ValueError):
                release.registry(self.projects, "1.2.3", confirm=True)

    def test_commands(self):
        args = ["v1.2.3", "--assets", str(self.assets), "--dist", str(self.dist)]
        with patch.object(release, "published", side_effect=AssertionError):
            with patch.object(release.sys, "argv", [release.__file__, "check"] + args):
                runpy.run_path(release.__file__, run_name="__main__")
        with patch.object(release, "published", return_value={}):
            release.main(["preflight"] + args)
        draft = {"isDraft": True, "assets": [{"name": n, "digest": "sha256:" + self.digest} for n in self.names]}
        with patch.object(release.sys, "stdin", io.StringIO(json.dumps(draft))):
            release.main(["draft"] + args + ["--pending", str(self.root / "other")])
        with patch.object(release.sys, "stdin", io.StringIO(json.dumps(draft))):
            with patch.object(release, "published", side_effect=self.projects.values()):
                release.main(["confirm"] + args)


if __name__ == "__main__":
    with redirect_stdout(io.StringIO()):
        unittest.main()
