"""Mirror the generated Java binding packages under https://runtimeconditions.io/maven/.

Maven Central sends no CORS headers, so a page cannot download a jar from it.
The Java profiler's WebAssembly build downloads its binding jars from this
mirror instead. For each artifact of each group in GROUPS, this script takes
the newest KEEP releases from Maven Central, checks every jar and POM against
the SHA-256 Maven Central publishes beside it, and writes them in the Maven
layout:

    maven/<group path>/<artifact>/maven-metadata.xml            the versions mirrored
    maven/<group path>/<artifact>/<version>/<artifact>-<version>.jar[.sha256]
    maven/<group path>/<artifact>/<version>/<artifact>-<version>.pom[.sha256]
    maven/<group path>/index.json                               every artifact, its versions
                                                                and the Java packages it binds

so any Maven client, and the profiler's resolver, can read it. Like /wasm/, it
is rebuilt on every deploy and nothing it publishes is committed here.

A problem with one artifact only affects that artifact: it keeps its files
from --previous, the last tree that built, or is left out. Requests are
retried before they count as failures.

Run: python3 tooling/wasm/mirror_maven.py --output DIR [--previous DIR]
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile
import urllib.error
import urllib.request
from xml.sax.saxutils import escape
import zipfile

import build_wasm_site
from build_wasm_site import retried, sha256

SOURCE = "https://repo1.maven.org/maven2"
GROUPS = ("io.runtimeconditions.bindings",)
# Releases kept per artifact, and the most /maven/ may hold, which leaves
# /wasm/ its share of GitHub Pages' 1 GB.
KEEP = 10
SIZE_LIMIT = 50 * 1000 * 1000
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
VERSION = re.compile(r"^[0-9][A-Za-z0-9._-]*$")
ARTIFACT_ERRORS = (OSError, ValueError, KeyError, zipfile.BadZipFile)


# Seconds per request. The files are small, so a request that takes longer has stalled.
TIMEOUT = 30


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "runtimeconditions-site"})

    def read():
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read()

    return retried(read)


def group_url(group):
    return f"{SOURCE}/{group.replace('.', '/')}/"


def artifacts(group):
    """The artifacts in a group, from Maven Central's folder listing."""
    listing = fetch(group_url(group)).decode("utf-8")
    names = sorted(set(re.findall(r'href="([A-Za-z0-9][A-Za-z0-9._-]*)/"', listing)))
    if not names:
        raise ValueError(f"Maven Central lists no artifacts in {group}")
    return names


def version_key(version):
    """Orders release versions as Maven does for plain releases: number by number."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"[.-]", version)]


def releases(group, artifact):
    """The newest KEEP release versions of an artifact; snapshots are left out."""
    xml = fetch(group_url(group) + f"{artifact}/maven-metadata.xml").decode("utf-8")
    versions = [v for v in re.findall(r"<version>\s*([^<\s]+)\s*</version>", xml) if not v.endswith("-SNAPSHOT")]
    for version in versions:
        if not VERSION.fullmatch(version):
            raise ValueError(f"{group}:{artifact} has a version Maven Central lists as {version!r}")
    return sorted(set(versions), key=version_key)[-KEEP:]


def bound_packages(jar):
    """The Java package a binding jar binds, from its runtimeconditions.bindings.yaml."""
    with zipfile.ZipFile(jar) as archive:
        try:
            text = archive.read("runtimeconditions/runtimeconditions.bindings.yaml").decode("utf-8")
        except KeyError:
            return []
    block = text.split("\npackage:\n", 1)[1] if "\npackage:\n" in text else ""
    match = re.search(r"^  name: ['\"]?([\w.]+)", block, re.M)
    return [match[1]] if match else []


def mirror_artifact(group, artifact, destination):
    """Download, verify and write one artifact's releases. Returns its index entry."""
    versions = releases(group, artifact)
    if not versions:
        raise ValueError(f"{group}:{artifact} has no release on Maven Central")
    packages = set()
    for version in versions:
        folder = destination / version
        folder.mkdir(parents=True)
        for extension in ("jar", "pom"):
            name = f"{artifact}-{version}.{extension}"
            url = group_url(group) + f"{artifact}/{version}/{name}"
            data = fetch(url)
            published = fetch(url + ".sha256").decode("ascii").split()[0].lower()
            (folder / name).write_bytes(data)
            if sha256(folder / name) != published:
                raise ValueError(f"{group}:{artifact}:{version}: {name} does not match the SHA-256 Maven Central publishes")
            (folder / f"{name}.sha256").write_text(published + "\n", encoding="ascii")
        packages.update(bound_packages(folder / f"{artifact}-{version}.jar"))
    metadata = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<metadata>\n"
        f"  <groupId>{escape(group)}</groupId>\n  <artifactId>{escape(artifact)}</artifactId>\n  <versioning>\n"
        f"    <latest>{versions[-1]}</latest>\n    <release>{versions[-1]}</release>\n    <versions>\n"
        + "".join(f"      <version>{version}</version>\n" for version in versions)
        + "    </versions>\n  </versioning>\n</metadata>\n")
    (destination / "maven-metadata.xml").write_text(metadata, encoding="utf-8")
    print(f"Mirrored {group}:{artifact} {', '.join(versions)}", flush=True)
    return {"versions": versions, "latest": versions[-1], "packages": sorted(packages)}


def build(output, groups=GROUPS, previous=None):
    """Mirror every artifact of every group into output/maven.

    Returns {group: {artifact: {"error": message or None, "kept": bool}}}.
    """
    root = output / "maven"
    if root.exists():
        raise ValueError(f"{root} already exists; the mirror is written into a fresh site tree")
    outcome = {}
    with tempfile.TemporaryDirectory(prefix="rc-maven-") as temporary:
        for group in groups:
            path = Path(*group.split("."))
            index, outcome[group] = {}, {}
            for artifact in artifacts(group):
                if not NAME.fullmatch(artifact):
                    continue
                staging = Path(temporary) / group / artifact
                target = root / path / artifact
                try:
                    index[artifact] = mirror_artifact(group, artifact, staging)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(staging), str(target))
                    outcome[group][artifact] = {"error": None, "kept": False}
                except ARTIFACT_ERRORS as error:
                    old = previous / path / artifact if previous else None
                    old_index = previous / path / "index.json" if previous else None
                    kept = bool(old and old.is_dir() and old_index and old_index.is_file()
                                and artifact in json.loads(old_index.read_text(encoding="utf-8")).get("artifacts", {}))
                    if kept:
                        shutil.copytree(old, target)
                        index[artifact] = json.loads(old_index.read_text(encoding="utf-8"))["artifacts"][artifact]
                    consequence = "keeping the files mirrored before" if kept else "it is left out"
                    print(f"::warning title=Maven mirror::{group}:{artifact}: {error}; {consequence}", flush=True)
                    outcome[group][artifact] = {"error": str(error), "kept": kept}
            if index:
                (root / path).mkdir(parents=True, exist_ok=True)
                (root / path / "index.json").write_text(
                    json.dumps({"group": group, "artifacts": dict(sorted(index.items()))}, indent=2) + "\n", encoding="utf-8")
    total = sum(item.stat().st_size for item in root.rglob("*") if item.is_file()) if root.exists() else 0
    if total > SIZE_LIMIT:
        raise ValueError(f"/maven/ would hold {total / 1e6:.0f} MB, more than its {SIZE_LIMIT / 1e6:.0f} MB share of the site")
    return outcome


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, required=True, help="the assembled site; the mirror is written to its maven/ folder")
    parser.add_argument("--previous", type=Path, help="the /maven/ tree of the last build, whose files a failed artifact keeps")
    args = parser.parse_args()
    previous = args.previous.resolve() if args.previous and args.previous.is_dir() else None
    outcome = build(args.output.resolve(), GROUPS, previous)
    for group, items in outcome.items():
        failed = [name for name, item in items.items() if item["error"]]
        print(f"Mirrored {group}: {len(items) - len(failed)} of {len(items)} artifacts"
              + (f"; failed: {', '.join(failed)}" if failed else ""), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, urllib.error.URLError) as error:
        raise SystemExit(f"mirror_maven: {error}")
