"""Tests for mirror_maven.py. Run: python3 -m unittest tooling/wasm/test_mirror_maven.py

Maven Central is replaced with a stand-in, so the tests need no network.
"""

import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mirror_maven as mirror  # noqa: E402

BASE = mirror.SOURCE + "/io/runtimeconditions/bindings/"


def jar(package):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("runtimeconditions/runtimeconditions.bindings.yaml",
                         f"apiVersion: x\npackage:\n  language: java\n  coordinate: g:a\n  name: {package}\n  version: 1\ndeclarations: []\n")
    return buffer.getvalue()


class Central:
    """Stands in for Maven Central: {url: bytes}, with .sha256 files derived unless given."""

    def __init__(self, artifacts, broken=()):
        self.files = {BASE: "".join(f'<a href="{name}/">{name}/</a>' for name in artifacts).encode() + b'<a href="../">../</a>'}
        self.broken = set(broken)
        for name, versions in artifacts.items():
            listed = "".join(f"<version>{version}</version>" for version in versions)
            self.files[f"{BASE}{name}/maven-metadata.xml"] = f"<metadata><versioning><versions>{listed}</versions></versioning></metadata>".encode()
            for version in versions:
                stem = f"{BASE}{name}/{version}/{name}-{version}"
                self.files[stem + ".jar"] = jar("io.runtimeconditions.bindings." + name.replace("runtimeconditions-", "").replace("-", ""))
                self.files[stem + ".pom"] = f"<project><artifactId>{name}</artifactId></project>".encode()

    def fetch(self, url):
        if any(part in url for part in self.broken):
            raise urllib.error.HTTPError(url, 503, "unavailable", None, None)
        if url.endswith(".sha256") and url not in self.files:
            return (hashlib.sha256(self.files[url[:-7]]).hexdigest() + "  file\n").encode()
        if url not in self.files:
            raise urllib.error.HTTPError(url, 404, "not found", None, None)
        return self.files[url]


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.output = Path(self.temporary.name) / "site"
        self.output.mkdir()
        patcher = mock.patch.object(mirror.build_wasm_site, "RETRY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temporary.cleanup)

    def run_mirror(self, central, previous=None):
        with mock.patch.object(mirror, "fetch", central.fetch):
            return mirror.build(self.output, previous=previous)

    def test_mirrors_every_release_in_the_maven_layout_with_an_index(self):
        central = Central({"runtimeconditions-env-configuration": ["0.1.0", "0.2.0", "0.3.0-SNAPSHOT"], "runtimeconditions-gpu": ["0.2.0"]})
        outcome = self.run_mirror(central)
        root = self.output / "maven/io/runtimeconditions/bindings"
        self.assertEqual(outcome["io.runtimeconditions.bindings"]["runtimeconditions-gpu"], {"error": None, "kept": False})
        env = root / "runtimeconditions-env-configuration"
        self.assertEqual(sorted(path.name for path in env.iterdir()), ["0.1.0", "0.2.0", "maven-metadata.xml"])
        self.assertEqual(sorted(path.name for path in (env / "0.2.0").iterdir()), [
            "runtimeconditions-env-configuration-0.2.0.jar", "runtimeconditions-env-configuration-0.2.0.jar.sha256",
            "runtimeconditions-env-configuration-0.2.0.pom", "runtimeconditions-env-configuration-0.2.0.pom.sha256"])
        data = (env / "0.2.0/runtimeconditions-env-configuration-0.2.0.jar").read_bytes()
        self.assertEqual((env / "0.2.0/runtimeconditions-env-configuration-0.2.0.jar.sha256").read_text().strip(), hashlib.sha256(data).hexdigest())
        metadata = (env / "maven-metadata.xml").read_text()
        self.assertIn("<release>0.2.0</release>", metadata)
        self.assertIn("<version>0.1.0</version>", metadata)
        self.assertNotIn("SNAPSHOT", metadata)
        index = json.loads((root / "index.json").read_text())
        self.assertEqual(index["artifacts"]["runtimeconditions-env-configuration"],
                         {"versions": ["0.1.0", "0.2.0"], "latest": "0.2.0", "packages": ["io.runtimeconditions.bindings.envconfiguration"]})

    def test_keeps_only_the_newest_releases(self):
        versions = [f"0.{minor}.0" for minor in range(12)] + ["0.10.1"]
        self.run_mirror(Central({"runtimeconditions-gpu": versions}))
        index = json.loads((self.output / "maven/io/runtimeconditions/bindings/index.json").read_text())
        self.assertEqual(index["artifacts"]["runtimeconditions-gpu"]["versions"][-3:], ["0.10.0", "0.10.1", "0.11.0"])
        self.assertEqual(len(index["artifacts"]["runtimeconditions-gpu"]["versions"]), mirror.KEEP)

    def test_refuses_a_file_that_does_not_match_its_published_digest(self):
        central = Central({"runtimeconditions-gpu": ["0.2.0"], "runtimeconditions-cql": ["0.1.0"]})
        central.files[f"{BASE}runtimeconditions-gpu/0.2.0/runtimeconditions-gpu-0.2.0.jar.sha256"] = b"0" * 64
        outcome = self.run_mirror(central)["io.runtimeconditions.bindings"]
        self.assertIn("does not match the SHA-256", outcome["runtimeconditions-gpu"]["error"])
        self.assertFalse((self.output / "maven/io/runtimeconditions/bindings/runtimeconditions-gpu").exists())
        index = json.loads((self.output / "maven/io/runtimeconditions/bindings/index.json").read_text())
        self.assertEqual(list(index["artifacts"]), ["runtimeconditions-cql"])

    def test_a_failed_artifact_keeps_the_files_of_the_previous_tree(self):
        first = Central({"runtimeconditions-gpu": ["0.2.0"], "runtimeconditions-cql": ["0.1.0"]})
        self.run_mirror(first)
        previous = Path(self.temporary.name) / "previous"
        (self.output / "maven").rename(previous)
        second = Central({"runtimeconditions-gpu": ["0.2.0", "0.3.0"], "runtimeconditions-cql": ["0.1.0"]}, broken=["runtimeconditions-gpu/"])
        outcome = self.run_mirror(second, previous=previous)["io.runtimeconditions.bindings"]
        self.assertEqual(outcome["runtimeconditions-gpu"]["kept"], True)
        index = json.loads((self.output / "maven/io/runtimeconditions/bindings/index.json").read_text())
        self.assertEqual(index["artifacts"]["runtimeconditions-gpu"]["versions"], ["0.2.0"])
        self.assertTrue((self.output / "maven/io/runtimeconditions/bindings/runtimeconditions-gpu/0.2.0/runtimeconditions-gpu-0.2.0.jar").is_file())

    def test_refuses_an_empty_group_and_a_tree_that_is_too_large(self):
        with self.assertRaisesRegex(ValueError, "lists no artifacts"):
            self.run_mirror(Central({}))
        with mock.patch.object(mirror, "SIZE_LIMIT", 10), self.assertRaisesRegex(ValueError, "share of the site"):
            self.output = Path(self.temporary.name) / "site2"
            self.output.mkdir()
            self.run_mirror(Central({"runtimeconditions-gpu": ["0.2.0"]}))

    def test_refuses_to_write_into_an_existing_tree(self):
        (self.output / "maven").mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.run_mirror(Central({"runtimeconditions-gpu": ["0.2.0"]}))


if __name__ == "__main__":
    unittest.main()
