"""Publish the WebAssembly release builds of the Runtime Conditions profilers
under https://runtimeconditions.io/wasm/.

Each profiler in profilers.json attaches a WebAssembly archive and a checksum
file to its stable GitHub releases. This script takes the newest of those
releases, checks every archive against its release's checksum file, and
unpacks the files into the site:

    wasm/<id>/<tag>/<file>       the files of one release
    wasm/<id>/latest/<file>      the files of the newest release

That is all /wasm/ holds. GitHub Pages serves the files with cross-origin
access, so a page can load them from runtimeconditions.io or any other site.

Like the extensions catalog, /wasm/ is rebuilt from its sources on every
deploy, so nothing it publishes is committed here.

A problem with one profiler's releases only affects that profiler. A
profiler with no release carrying an archive yet is skipped. If a profiler's
releases cannot be fetched or fail their checks, it is reported as a warning
and keeps the files of --previous, the last /wasm/ tree that built, so the
site still deploys with what it served before. The one exception is the
release named by --expect, the release that asked for the build: if it
cannot be published, the build fails, so a release is never silently missing.
Network requests are retried before they count as failures.

Run: python3 tooling/wasm/build_wasm_site.py --output DIR [--previous DIR] [--expect go=v1.2.3]
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
TAG = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
PROFILER_ID = re.compile(r"^[a-z][a-z0-9-]*$")
REPOSITORY = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# Releases kept per profiler, and the most /wasm/ may hold: GitHub Pages caps a
# published site at 1 GB, and the rest of the site, /maven/ included, needs room too.
KEEP = 5
SIZE_LIMIT = 850 * 1000 * 1000
FIELDS = ("id", "repository", "archive", "checksums", "module")
# Attempts per request, and the wait before the first retry, doubled each time.
ATTEMPTS = 3
RETRY_SECONDS = 2.0
# Problems with one profiler's releases: unreachable, malformed or failing checks.
PROFILER_ERRORS = (OSError, ValueError, KeyError, tarfile.TarError)


def retried(request):
    """request(), retried on rate limits, server errors and network failures."""
    for attempt in range(ATTEMPTS):
        try:
            return request()
        except urllib.error.HTTPError as error:
            if error.code not in (403, 429) and error.code < 500 or attempt == ATTEMPTS - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == ATTEMPTS - 1:
                raise
        time.sleep(RETRY_SECONDS * 2 ** attempt)


def api(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "runtimeconditions-site"}
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request("https://api.github.com/" + path, headers=headers)

    def fetch():
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)

    return retried(fetch)


def download(url, target):
    request = urllib.request.Request(url, headers={"User-Agent": "runtimeconditions-site"})

    def fetch():
        with urllib.request.urlopen(request, timeout=120) as response, target.open("wb") as stream:
            shutil.copyfileobj(response, stream)

    retried(fetch)


def load_profilers(path):
    profilers = json.loads(path.read_text(encoding="utf-8"))["profilers"]
    seen = set()
    for profiler in profilers:
        missing = [field for field in FIELDS if not profiler.get(field)]
        if missing:
            raise ValueError(f"{path.name}: profiler {profiler.get('id', '?')} lacks {', '.join(missing)}")
        unknown = sorted(set(profiler) - set(FIELDS))
        if unknown:
            raise ValueError(f"{path.name}: profiler {profiler['id']} has unknown fields {', '.join(unknown)}")
        if not PROFILER_ID.fullmatch(profiler["id"]):
            raise ValueError(f"{path.name}: profiler id {profiler['id']!r} must be lower-case letters, digits and dashes")
        if profiler["id"] in seen:
            raise ValueError(f"{path.name}: profiler id {profiler['id']} is listed twice")
        if not REPOSITORY.fullmatch(profiler["repository"]):
            raise ValueError(f"{path.name}: {profiler['id']} repository must be owner/name")
        if "{tag}" not in profiler["archive"] and "{version}" not in profiler["archive"]:
            raise ValueError(f"{path.name}: {profiler['id']} archive name must contain {{tag}} or {{version}}")
        if not FILE_NAME.fullmatch(profiler["module"]):
            raise ValueError(f"{path.name}: {profiler['id']} module must be a plain file name")
        seen.add(profiler["id"])
    return profilers


def archive_name(profiler, tag):
    return profiler["archive"].format(tag=tag, version=tag[1:])


def stable(release):
    return bool(TAG.fullmatch(release["tag_name"])) and not release["draft"] and not release["prerelease"]


def carries_archive(profiler, release):
    names = {asset["name"] for asset in release["assets"]}
    return {archive_name(profiler, release["tag_name"]), profiler["checksums"]} <= names


def version_key(release):
    return tuple(map(int, TAG.fullmatch(release["tag_name"]).groups()))


def select_releases(profiler, expected=""):
    """The newest stable releases of one profiler that carry its archive.

    expected is the tag of the release that asked for this build, if any. It is
    fetched by itself too, because a release just published can be missing from
    the release list for a moment, and it must end up on the site.
    """
    repository = profiler["repository"]
    by_tag, page = {}, 1
    while True:
        batch = api(f"repos/{repository}/releases?per_page=100&page={page}")
        by_tag.update((release["tag_name"], release) for release in batch)
        if len(batch) < 100:
            break
        page += 1
    if expected:
        if not TAG.fullmatch(expected):
            raise ValueError(f"{profiler['id']}: expected tag {expected!r} is not vMAJOR.MINOR.PATCH")
        by_tag[expected] = api(f"repos/{repository}/releases/tags/{expected}")
    candidates = sorted((release for release in by_tag.values() if stable(release)), key=version_key, reverse=True)
    selected = [release for release in candidates if carries_archive(profiler, release)][:KEEP]
    if expected and expected not in {release["tag_name"] for release in selected}:
        raise ValueError(
            f"{profiler['id']} {expected} asked for this build, but it is not a stable release carrying "
            f"{archive_name(profiler, expected)} and {profiler['checksums']}, or {KEEP} newer releases do")
    return selected


def read_checksums(path):
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64}) [ *]([A-Za-z0-9._-]+)", line.strip())
        if not match or match[2] in result:
            raise ValueError(f"invalid or duplicate entry in {path.name}: {line!r}")
        result[match[2]] = match[1]
    return result


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage(profiler, release, output, temporary):
    """Download, verify and unpack one release into output/<id>/<tag>/.

    Returns the names of the files unpacked.
    """
    tag = release["tag_name"]
    name = archive_name(profiler, tag)
    base = f"https://github.com/{profiler['repository']}/releases/download/{tag}/"
    work = temporary / profiler["id"] / tag
    work.mkdir(parents=True)
    download(base + name, work / name)
    download(base + profiler["checksums"], work / profiler["checksums"])
    expected = read_checksums(work / profiler["checksums"]).get(name)
    if expected is None or sha256(work / name) != expected:
        raise ValueError(f"{profiler['id']} {tag}: {name} is missing from {profiler['checksums']} or does not match it")

    destination = output / profiler["id"] / tag
    destination.mkdir(parents=True)
    with tarfile.open(work / name, "r:gz") as archive:
        members = archive.getmembers()
        names = [member.name.removeprefix("./") for member in members]
        for member, file in zip(members, names):
            # The archive is a flat set of regular files: no folders, links or
            # paths, so nothing can land outside the release folder.
            if not member.isfile() or not FILE_NAME.fullmatch(file) or names.count(file) > 1:
                raise ValueError(f"{profiler['id']} {tag}: {name} may only hold plain, uniquely named files, not {member.name!r}")
        if profiler["module"] not in names:
            raise ValueError(f"{profiler['id']} {tag}: {name} does not contain {profiler['module']}")
        for member, file in zip(members, names):
            with archive.extractfile(member) as source, (destination / file).open("wb") as target:
                shutil.copyfileobj(source, target)
            (destination / file).chmod(0o644)
    print(f"Verified and published {profiler['id']} {tag}: {', '.join(sorted(names))}", flush=True)
    return sorted(names)


def build(output, profilers, expected, previous=None):
    """Publish every profiler's releases into output/wasm.

    Returns {id: {"published": [tag, ...], "error": message or None, "kept": bool}},
    where kept means a failed profiler kept its files from previous.
    """
    root = output / "wasm"
    if root.exists():
        raise ValueError(f"{root} already exists; releases are published into a fresh site tree")
    unknown = set(expected) - {profiler["id"] for profiler in profilers}
    if unknown:
        raise ValueError(f"no profiler with id {', '.join(sorted(unknown))} in profilers.json")
    outcome = {}
    with tempfile.TemporaryDirectory(prefix="rc-wasm-") as temporary:
        for profiler in profilers:
            name = profiler["id"]
            # Each profiler is staged on its own and moved into place only once
            # all its releases have passed, so a failure never leaves half of it.
            staging = Path(temporary) / name
            try:
                releases = select_releases(profiler, expected.get(name, ""))
                for release in releases:
                    stage(profiler, release, staging / "out", staging / "work")
                if releases:
                    shutil.copytree(staging / "out" / name / releases[0]["tag_name"], staging / "out" / name / "latest")
                    root.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(staging / "out" / name), str(root / name))
                else:
                    print(f"{name}: no stable release of {profiler['repository']} carries a WebAssembly archive yet", flush=True)
                outcome[name] = {"published": [release["tag_name"] for release in releases], "error": None, "kept": False}
            except PROFILER_ERRORS as error:
                if name in expected:
                    raise
                kept = previous is not None and (previous / name).is_dir()
                if kept:
                    root.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(previous / name, root / name)
                consequence = "keeping the files published before" if kept else "it is left out"
                # A GitHub Actions annotation, shown on the workflow run.
                print(f"::warning title=WebAssembly releases::{name}: {error}; {consequence}", flush=True)
                outcome[name] = {"published": [], "error": str(error), "kept": kept}
    total = sum(path.stat().st_size for path in root.rglob("*") if path.is_file()) if root.exists() else 0
    if total > SIZE_LIMIT:
        raise ValueError(f"/wasm/ would hold {total / 1e6:.0f} MB, more than the {SIZE_LIMIT / 1e6:.0f} MB "
                         "that keeps the site under GitHub Pages' 1 GB limit")
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, required=True, help="the assembled site; releases are written to its wasm/ folder")
    parser.add_argument("--config", type=Path, default=HERE / "profilers.json")
    parser.add_argument("--previous", type=Path,
                        help="the /wasm/ tree of the last build, whose files a failed profiler keeps")
    parser.add_argument("--expect", action="append", default=[], metavar="ID=TAG",
                        help="a release that must be published, such as the one that asked for this build")
    args = parser.parse_args()
    expected = {}
    for item in args.expect:
        profiler_id, _, tag = item.partition("=")
        if not profiler_id or not tag:
            raise ValueError(f"--expect {item!r} must be ID=TAG")
        expected[profiler_id] = tag
    previous = args.previous.resolve() if args.previous and args.previous.is_dir() else None
    outcome = build(args.output.resolve(), load_profilers(args.config), expected, previous)
    print("Published /wasm/ for " + ", ".join(
        f"{key} ({len(item['published'])} release(s))" if not item["error"]
        else f"{key} (failed; {'kept the previous files' if item['kept'] else 'left out'})"
        for key, item in outcome.items()), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        raise SystemExit(f"build_wasm_site: {error}")
