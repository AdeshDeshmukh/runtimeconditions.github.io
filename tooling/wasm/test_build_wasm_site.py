"""Tests for build_wasm_site.py. Run: python3 -m unittest tooling/wasm/test_build_wasm_site.py

The GitHub API and release downloads are replaced with stand-ins, so the tests
need no network.
"""

import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_wasm_site as build  # noqa: E402

GO = {
    "id": "go",
    "repository": "runtimeconditions/go-rc-profiler",
    "archive": "go-rc-profiler_{tag}_js_wasm.tar.gz",
    "checksums": "checksums.txt",
    "module": "go-rc-profiler.wasm",
}
LATER = {**GO, "id": "rust", "repository": "runtimeconditions/rust-rc-profiler",
         "archive": "rust-rc-profiler_{version}_wasm.tar.gz", "checksums": "SHA256SUMS", "module": "rust-rc-profiler.wasm"}


def release(profiler, tag, *, archive=True, draft=False, prerelease=False):
    names = [build.archive_name(profiler, tag), profiler["checksums"]] if archive else ["other.zip"]
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": [{"name": name} for name in names],
            "published_at": "2026-12-06T10:00:00Z", "html_url": f"https://github.com/{profiler['repository']}/releases/tag/{tag}"}


def tarball(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in files.items():
            if isinstance(data, tarfile.TarInfo):
                archive.addfile(data)
                continue
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def module_files(tag):
    return {"go-rc-profiler.wasm": b"\0asm" + tag.encode(), "wasm_exec.js": b"// glue", "profiler.js": b"export {}"}


class GitHub:
    """Stands in for the GitHub API and for release downloads."""

    def __init__(self, releases, archives=None, checksums=None):
        self.releases = releases  # repository -> [release]
        self.archives = archives or {}  # url -> bytes
        self.checksums = checksums or {}  # url -> text, when not derived from the archives

    def api(self, path):
        parts = path.split("?")[0].split("/")
        repository = "/".join(parts[1:3])
        if parts[3:5] == ["releases", "tags"]:
            return next(item for item in self.releases[repository] if item["tag_name"] == parts[5])
        return self.releases.get(repository, [])

    def download(self, url, target):
        if url in self.archives:
            target.write_bytes(self.archives[url])
            return
        if url in self.checksums:
            target.write_text(self.checksums[url])
            return
        folder = url.rsplit("/", 1)[0] + "/"
        lines = [f"{hashlib.sha256(data).hexdigest()}  {key.rsplit('/', 1)[1]}"
                 for key, data in self.archives.items() if key.startswith(folder)]
        target.write_text("\n".join(lines) + "\n")

    def patch(self):
        return mock.patch.multiple(build, api=self.api, download=self.download)


def url(profiler, tag, name=None):
    return f"https://github.com/{profiler['repository']}/releases/download/{tag}/{name or build.archive_name(profiler, tag)}"


class ConfigTests(unittest.TestCase):
    def write(self, profilers):
        path = Path(tempfile.mkdtemp()) / "profilers.json"
        path.write_text(json.dumps({"profilers": profilers}))
        return path

    def test_the_committed_registry_is_valid(self):
        profilers = build.load_profilers(build.HERE / "profilers.json")
        self.assertIn("go", [profiler["id"] for profiler in profilers])

    def test_rejects_bad_entries(self):
        for broken, message in [
            ({**GO, "id": "Go"}, "lower-case"),
            ({**GO, "name": "Go profiler"}, "unknown fields name"),
            ({**GO, "archive": "fixed.tar.gz"}, "{tag}"),
            ({**GO, "module": "dist/x.wasm"}, "plain file name"),
            ({**GO, "repository": "go-rc-profiler"}, "owner/name"),
            ({key: value for key, value in GO.items() if key != "checksums"}, "lacks checksums"),
        ]:
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                build.load_profilers(self.write([broken]))
        with self.assertRaisesRegex(ValueError, "listed twice"):
            build.load_profilers(self.write([GO, GO]))


class SelectionTests(unittest.TestCase):
    def test_keeps_the_newest_stable_releases_that_carry_an_archive(self):
        releases = [release(GO, f"v0.{minor}.0") for minor in range(1, 9)] + [
            release(GO, "v0.9.0", archive=False),
            release(GO, "v0.10.0-rc.1"),
            release(GO, "v0.10.0", prerelease=True),
            release(GO, "v0.11.0", draft=True),
        ]
        with GitHub({GO["repository"]: releases}).patch():
            selected = build.select_releases(GO)
        self.assertEqual([item["tag_name"] for item in selected], ["v0.8.0", "v0.7.0", "v0.6.0", "v0.5.0", "v0.4.0"])

    def test_a_profiler_without_archives_yet_selects_nothing(self):
        with GitHub({GO["repository"]: [release(GO, "v0.9.2", archive=False)]}).patch():
            self.assertEqual(build.select_releases(GO), [])

    def test_the_release_that_asked_for_the_build_must_be_selected(self):
        github = GitHub({GO["repository"]: [release(GO, "v1.0.0"), release(GO, "v1.1.0", archive=False)]})
        with github.patch():
            self.assertEqual(build.select_releases(GO, "v1.0.0")[0]["tag_name"], "v1.0.0")
            with self.assertRaisesRegex(ValueError, "v1.1.0 asked for this build"):
                build.select_releases(GO, "v1.1.0")
            with self.assertRaisesRegex(ValueError, "not vMAJOR.MINOR.PATCH"):
                build.select_releases(GO, "latest")

    def test_the_release_that_asked_is_found_even_when_the_list_lags(self):
        listed = [release(GO, "v1.0.0")]
        github = GitHub({GO["repository"]: listed})
        fresh = release(GO, "v1.1.0")
        github.api = lambda path, base=github.api: fresh if path.endswith("/releases/tags/v1.1.0") else base(path)
        with mock.patch.multiple(build, api=github.api, download=github.download):
            self.assertEqual([item["tag_name"] for item in build.select_releases(GO, "v1.1.0")], ["v1.1.0", "v1.0.0"])


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(tempfile.mkdtemp())
        self.temporary = Path(tempfile.mkdtemp())

    def stage(self, archive, checksums=None):
        github = GitHub({}, {url(GO, "v1.0.0"): archive}, {url(GO, "v1.0.0", "checksums.txt"): checksums} if checksums else None)
        with github.patch():
            return build.stage(GO, release(GO, "v1.0.0"), self.output, self.temporary)

    def test_unpacks_a_verified_archive(self):
        names = self.stage(tarball(module_files("v1.0.0")))
        folder = self.output / "go/v1.0.0"
        self.assertEqual(names, ["go-rc-profiler.wasm", "profiler.js", "wasm_exec.js"])
        self.assertEqual(sorted(path.name for path in folder.iterdir()), names)
        self.assertEqual((folder / "go-rc-profiler.wasm").read_bytes(), b"\0asmv1.0.0")
        self.assertEqual((folder / "go-rc-profiler.wasm").stat().st_mode & 0o777, 0o644)

    def test_rejects_an_archive_that_does_not_match_its_checksum(self):
        wrong = f"{'0' * 64}  go-rc-profiler_v1.0.0_js_wasm.tar.gz\n"
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.stage(tarball(module_files("v1.0.0")), wrong)

    def test_rejects_an_archive_missing_from_the_checksums(self):
        with self.assertRaisesRegex(ValueError, "missing from checksums.txt"):
            self.stage(tarball(module_files("v1.0.0")), f"{'0' * 64}  something-else.tar.gz\n")

    def test_rejects_archives_that_are_not_flat_plain_files(self):
        link = tarfile.TarInfo("evil.js")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        for name, extra in [("a path", {"../escape.js": b"x"}), ("a folder", {"dist/x.js": b"x"}), ("a link", {"evil.js": link})]:
            with self.subTest(name), self.assertRaisesRegex(ValueError, "plain, uniquely named files"):
                self.temporary = Path(tempfile.mkdtemp())
                self.output = Path(tempfile.mkdtemp())
                self.stage(tarball({**module_files("v1.0.0"), **extra}))
            self.assertFalse((self.output.parent / "escape.js").exists())

    def test_rejects_an_archive_without_the_module(self):
        with self.assertRaisesRegex(ValueError, "does not contain go-rc-profiler.wasm"):
            self.stage(tarball({"profiler.js": b"export {}"}))


class BuildTests(unittest.TestCase):
    def test_publishes_only_the_release_files(self):
        tags = ["v1.0.0", "v1.1.0"]
        github = GitHub(
            {GO["repository"]: [release(GO, tag) for tag in tags], LATER["repository"]: [release(LATER, "v0.1.0", archive=False)]},
            {url(GO, tag): tarball(module_files(tag)) for tag in tags},
        )
        output = Path(tempfile.mkdtemp())
        with github.patch():
            outcome = build.build(output, [GO, LATER], {"go": "v1.1.0"})
        self.assertEqual(outcome, {
            "go": {"published": ["v1.1.0", "v1.0.0"], "error": None, "kept": False},
            "rust": {"published": [], "error": None, "kept": False},
        })
        root = output / "wasm"
        self.assertEqual((root / "go/latest/go-rc-profiler.wasm").read_bytes(), b"\0asmv1.1.0")
        self.assertEqual((root / "go/v1.0.0/go-rc-profiler.wasm").read_bytes(), b"\0asmv1.0.0")
        files = sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())
        self.assertEqual(files, [f"go/{folder}/{name}" for folder in ("latest", "v1.0.0", "v1.1.0")
                                 for name in ("go-rc-profiler.wasm", "profiler.js", "wasm_exec.js")])

    def test_refuses_an_unknown_profiler_or_an_existing_folder(self):
        output = Path(tempfile.mkdtemp())
        with self.assertRaisesRegex(ValueError, "no profiler with id rust"):
            build.build(output, [GO], {"rust": "v1.0.0"})
        (output / "wasm").mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            build.build(output, [GO], {})


class IsolationTests(unittest.TestCase):
    """A problem with one profiler's releases only affects that profiler."""

    def setUp(self):
        patcher = mock.patch.object(build, "RETRY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def github(self, *, broken_rust=None):
        rust_tag = "v0.2.0"
        archives = {url(GO, "v1.0.0"): tarball(module_files("v1.0.0"))}
        checksums = {}
        if broken_rust == "checksum":
            archives[url(LATER, rust_tag)] = tarball({"rust-rc-profiler.wasm": b"new"})
            checksums[url(LATER, rust_tag, "SHA256SUMS")] = f"{'0' * 64}  {build.archive_name(LATER, rust_tag)}\n"
        github = GitHub({GO["repository"]: [release(GO, "v1.0.0")], LATER["repository"]: [release(LATER, rust_tag)]},
                        archives, checksums)
        if broken_rust == "unreachable":
            original = github.api

            def api(path):
                if LATER["repository"] in path:
                    raise urllib.error.URLError("connection refused")
                return original(path)

            github.api = api
        return github

    def previous_tree(self):
        previous = Path(tempfile.mkdtemp()) / "wasm"
        (previous / "rust" / "v0.1.0").mkdir(parents=True)
        (previous / "rust" / "v0.1.0" / "rust-rc-profiler.wasm").write_bytes(b"published before")
        (previous / "go" / "v0.9.0").mkdir(parents=True)
        (previous / "go" / "v0.9.0" / "go-rc-profiler.wasm").write_bytes(b"old go")
        return previous

    def test_a_failing_profiler_does_not_stop_the_others(self):
        for broken in ("checksum", "unreachable"):
            with self.subTest(broken), self.github(broken_rust=broken).patch():
                output = Path(tempfile.mkdtemp())
                outcome = build.build(output, [GO, LATER], {})
                self.assertEqual(outcome["go"]["published"], ["v1.0.0"])
                self.assertTrue(outcome["rust"]["error"])
                self.assertFalse(outcome["rust"]["kept"])
                self.assertTrue((output / "wasm/go/latest/go-rc-profiler.wasm").is_file())
                self.assertFalse((output / "wasm/rust").exists())

    def test_a_failing_profiler_keeps_the_files_it_published_before(self):
        previous = self.previous_tree()
        with self.github(broken_rust="checksum").patch():
            output = Path(tempfile.mkdtemp())
            outcome = build.build(output, [GO, LATER], {}, previous)
        self.assertTrue(outcome["rust"]["kept"])
        self.assertEqual((output / "wasm/rust/v0.1.0/rust-rc-profiler.wasm").read_bytes(), b"published before")
        # A profiler that built is published fresh, not merged with what was there before.
        self.assertFalse((output / "wasm/go/v0.9.0").exists())
        self.assertTrue((output / "wasm/go/v1.0.0/go-rc-profiler.wasm").is_file())

    def test_the_release_that_asked_for_the_build_must_still_publish(self):
        with self.github(broken_rust="checksum").patch(), self.assertRaisesRegex(ValueError, "does not match"):
            build.build(Path(tempfile.mkdtemp()), [GO, LATER], {"rust": "v0.2.0"}, self.previous_tree())

    def test_a_profiler_is_never_left_half_published(self):
        # The newer release verifies, the older one does not: nothing of the profiler is published.
        tags = ["v1.0.0", "v1.1.0"]
        github = GitHub({GO["repository"]: [release(GO, tag) for tag in tags]},
                        {url(GO, tag): tarball(module_files(tag)) for tag in tags},
                        {url(GO, "v1.0.0", "checksums.txt"): f"{'0' * 64}  {build.archive_name(GO, 'v1.0.0')}\n"})
        with github.patch():
            output = Path(tempfile.mkdtemp())
            outcome = build.build(output, [GO], {})
        self.assertTrue(outcome["go"]["error"])
        self.assertFalse((output / "wasm").exists())


class SizeTests(unittest.TestCase):
    def test_a_wasm_tree_over_the_size_limit_fails_the_build(self):
        github = GitHub({GO["repository"]: [release(GO, "v1.0.0")]}, {url(GO, "v1.0.0"): tarball(module_files("v1.0.0"))})
        with github.patch(), mock.patch.object(build, "SIZE_LIMIT", 10), self.assertRaisesRegex(ValueError, "1 GB limit"):
            build.build(Path(tempfile.mkdtemp()), [GO], {})
        with github.patch():
            build.build(Path(tempfile.mkdtemp()), [GO], {})


class RetryTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(build, "RETRY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def failing(*errors):
        calls = []

        def request():
            calls.append(1)
            if len(calls) <= len(errors):
                raise errors[len(calls) - 1]
            return "answer"

        return request, calls

    @staticmethod
    def http(code):
        return urllib.error.HTTPError("https://api.github.com/x", code, "error", {}, None)

    def test_rate_limits_server_errors_and_network_failures_are_retried(self):
        request, calls = self.failing(self.http(503), urllib.error.URLError("reset"))
        self.assertEqual(build.retried(request), "answer")
        self.assertEqual(len(calls), 3)
        request, calls = self.failing(self.http(429))
        self.assertEqual(build.retried(request), "answer")

    def test_a_missing_page_is_not_retried(self):
        request, calls = self.failing(self.http(404))
        with self.assertRaises(urllib.error.HTTPError):
            build.retried(request)
        self.assertEqual(len(calls), 1)

    def test_it_gives_up_after_the_last_attempt(self):
        request, calls = self.failing(*[TimeoutError("slow")] * build.ATTEMPTS)
        with self.assertRaises(TimeoutError):
            build.retried(request)
        self.assertEqual(len(calls), build.ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
