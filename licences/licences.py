#!/usr/bin/env python3
"""Red when a library of this repository has a licence that is not on the list, or when nobody can say what its licence is.

lock_files.py reads the lock files that git has in HEAD, and asks osv-scanner about them. Nobody knows the licence of a
library that comes from somewhere else than crates.io, npm or PyPI, because osv-scanner speaks about its namesake there.
There are other files with libraries at which nobody looks yet, so each of them is red. So is a manifest that names
libraries when no lock file says which ones come. Whether a lock file fits its manifest is not looked at here: cargo
--locked and npm ci do that. The exceptions stand in .github/licences.toml:

    [[library]]
    lock = "crates/Cargo.lock"
    name = "strange"
    version = "0.2.3"
    licence = "GPL-3.0-only"  # or UNKNOWN, or "UNKNOWN, from git+https://example.com/strange#1111" with exactly this place
    reason = "Only a tool for the tests. Nothing of it goes out."
    waits_until = 2027-01-20

    [[file]]
    path = "MODULE.bazel.lock"
    sha256 = "..."  # of exactly this content
    reason = "Looked through by hand: the rules of Bazel and nothing else."
    waits_until = 2027-01-20

An entry is for exactly this and for nothing else. It counts only when exactly the same one stands in the base too. So
nobody brings a library and excuses it in one step: the entry comes first, in a pull request of its own. While nothing
needs it, it waits until its day, and that is at most 30 days away. After that it is red until somebody deletes it.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import selectors
import signal
import stat
import tarfile
import subprocess
import sys
import time
import tomllib
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True  # nothing may lie beside the files that checks.toml names
sys.path.append(str(Path(__file__).resolve().parent))  # python3 -I leaves this folder out
import lock_files
import manifests

LIST = ".github/licences.toml"
THINGS = {"library": ["lock", "name", "version", "licence"], "file": ["path", "sha256"]}  # what an entry is for
SPDX = r"(?!AND|OR|WITH|NONE|NOASSERTION|LicenseRef-)[a-zA-Z0-9.-]+"  # one name in an expression, and no name begins like these
# MPL-2.0 is on the list because it asks only that changed files of the library itself
# stay open, and we change none. A licence WITH an exception counts only when exactly this pair stands here.
LICENCES = [
    "Apache-2.0",
    "MIT",
    "MIT-0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "ISC",
    "Zlib",
    "0BSD",
    "CC0-1.0",
    "Unlicense",
    "Unicode-3.0",
    "BSL-1.0",
    "MPL-2.0",
]


def git(*words):
    return subprocess.run(["git", *words], check=True, stdout=subprocess.PIPE).stdout.decode(errors="backslashreplace")


def content(path):
    """What git has in HEAD, as the bytes that it is."""
    return subprocess.run(["git", "cat-file", "blob", f"HEAD:{path}"], check=True, stdout=subprocess.PIPE).stdout


def thing(kind, entry):
    """What an entry is for. Another form is a ValueError."""
    fields = [*THINGS[kind], "reason", "waits_until"]
    if not isinstance(entry, dict) or sorted(entry) != sorted(fields):
        raise ValueError(f"an entry of [[{kind}]] has {', '.join(fields)} and nothing else, and not {entry}")
    if type(entry["waits_until"]) is not datetime.date:  # for isinstance a date with a time is a date, too
        raise ValueError(f"waits_until has to be a day: {entry}")
    if not all(isinstance(entry[field], str) and entry[field].strip() for field in fields[:-1]):
        raise ValueError(f"everything but waits_until has to be a text with something in it: {entry}")
    return kind, *(entry[field] for field in THINGS[kind])


def read_list(commit):
    """The entries in this commit, each one under what it is for, and why the list is not right. Then it has no entry."""
    done = subprocess.run(["git", "cat-file", "blob", f"{commit}:{LIST}"], capture_output=True, check=False)
    entries = {}
    try:
        for kind, found in tomllib.loads(done.stdout.decode()).items():  # when there is no list, this is empty
            if kind not in THINGS or not isinstance(found, list):
                raise ValueError(f"it has [[library]] and [[file]], and not {kind}")
            for entry in found:
                if (what := thing(kind, entry)) in entries:
                    raise ValueError(f"two entries are for {' '.join(what[1:])}")
                entries[what] = entry
    except (ValueError, RecursionError) as why:
        return {}, str(why)
    return entries, None


def is_good(licence):
    """Is this an SPDX expression with which the list is content? AND needs every side, and OR needs one. Anything else is not good."""
    words = re.findall(r"[()]|[^ ()]+", licence)
    try:
        return read(words, ["OR", "AND"]) and not words
    except (ValueError, IndexError, RecursionError):
        return False


def read(words, signs):
    """Takes one expression out of these words. AND binds closer than OR, so it is read inside of it."""
    if not signs:
        return read_one(words)
    sides = [read(words, signs[1:])]
    while words[:1] == signs[:1]:
        words.pop(0)
        sides.append(read(words, signs[1:]))
    return any(sides) if signs[0] == "OR" else all(sides)


def read_one(words):
    """One licence, perhaps WITH an exception, or an expression in brackets."""
    word = words.pop(0)
    if word == "(":
        good = read(words, ["OR", "AND"])
        if words.pop(0) != ")":
            raise ValueError("a bracket stays open")
        return good
    if words[:1] == ["WITH"]:
        word = " ".join([word, *words[:2]])
        del words[:2]
    if not re.fullmatch(rf"{SPDX}\+?( WITH {SPDX})?", word):
        raise ValueError(f"no licence: {word}")
    return word in LICENCES


def unread(paths, others, locks):
    """The files that need an entry, each with its content and the reason: nobody reads them yet, or no lock file is there for them."""
    files = {path: (content(path), "nobody looks at the licences in such a file yet") for path in others}
    named = {path: content(path) for path in paths if manifests.rule(path)}
    return files | {path: (named[path], why) for path, why in manifests.without_lock(named, [*locks, *others])}



"""Cargo manifests and lock files: owning workspace, exact edges, and frozen resolution."""

import re
import subprocess
import tempfile
import tomllib
from pathlib import Path


CARGO = "Cargo.toml"
LOCK = "Cargo.lock"
HEX64 = re.compile(r"[0-9a-f]{64}")
CRATES = lock_files.CRATES
TABLES = re.compile(r"((dev|build|optional|peer)[-_]?)?dependencies", re.IGNORECASE)
EDGE = re.compile(r"(?P<name>[A-Za-z0-9_-]+)(?: (?P<version>[0-9][^ ()]*))?(?: \((?P<source>[^()]+)\))?\Z")


def as_text(text):
    return text.decode() if isinstance(text, bytes) else text


def as_bytes(text):
    return text if isinstance(text, bytes) else text.encode()


def folder_of(path):
    return path.rpartition("/")[0]


def upwards(path):
    folder = folder_of(path)
    while folder:
        yield folder
        folder = folder.rpartition("/")[0]
    yield ""


def rel_to(folder, root):
    if not root:
        return folder or "."
    if folder == root:
        return "."
    return folder[len(root) + 1:] if folder.startswith(root + "/") else folder


def inside(folder, place):
    if not isinstance(place, str) or place.startswith("/") or "\\" in place:
        return None
    parts = []
    for one in f"{folder}/{place}".split("/"):
        if one in ("", "."):
            continue
        if one == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(one)
    return "/".join(parts)


def member_matches(pattern, rel):
    if not isinstance(pattern, str):
        return False
    pattern = pattern.removeprefix("./")
    if pattern.startswith("/") or ".." in pattern.split("/"):
        return False
    if rel == ".":
        return pattern == "."
    safe = pattern.replace("**", "\0")
    signs = re.escape(safe).replace(r"\*", "[^/]*").replace(r"\?", "[^/]").replace("\0", ".*")
    return re.fullmatch(signs, rel) is not None


def declared(workspace, rel):
    if not isinstance(workspace, dict):
        return False
    members, exclude = workspace.get("members", []), workspace.get("exclude", [])
    if not isinstance(members, list) or not isinstance(exclude, list):
        return False
    return (any(member_matches(one, rel) for one in members)
            and not any(member_matches(one, rel) for one in exclude))


def parse(files):
    docs, bad = {}, []
    for path, text in files.items():
        try:
            docs[path] = tomllib.loads(as_text(text))
        except (ValueError, UnicodeDecodeError, RecursionError) as error:
            bad.append((path, f"nobody can read {path} ({type(error).__name__}: {error})"))
    return docs, bad


def manifest_name(folder):
    return f"{folder}/{CARGO}" if folder else CARGO


def lock_name(folder):
    return f"{folder}/{LOCK}" if folder else LOCK


def owners(path, doc, docs):
    found = []
    folder = folder_of(path)
    pkg = doc.get("package")
    if isinstance(pkg, dict) and "workspace" in pkg:
        target = inside(folder, pkg.get("workspace"))
        if target is None:
            return [], f"{path} names a workspace path that does not stay inside the repository"
        if manifest_name(target) not in docs:
            return [], f"{path} names a workspace, and there is no {CARGO} there"
        found.append(target)
    for root in upwards(path):
        one = manifest_name(root)
        if one not in docs:
            continue
        workspace = docs[one].get("workspace")
        if not isinstance(workspace, dict):
            continue
        if root == folder or declared(workspace, rel_to(folder, root)):
            if root not in found:
                found.append(root)
    return found, None


def deps_of(doc):
    parts = [doc]
    target = doc.get("target")
    if isinstance(target, dict):
        parts += [part for part in target.values() if isinstance(part, dict)]
    for part in parts:
        if not isinstance(part, dict):
            continue
        for key, table in part.items():
            if TABLES.fullmatch(key) and isinstance(table, dict):
                for name, one in table.items():
                    yield name, one


def resolve_edge(ref, packages):
    match = EDGE.fullmatch(ref) if isinstance(ref, str) else None
    if match is None:
        return None
    name, version, source = match.group("name"), match.group("version"), match.group("source")
    found = []
    for one in packages:
        if not isinstance(one, dict) or one.get("name") != name:
            continue
        if version is not None and str(one.get("version")) != version:
            continue
        if source is not None and one.get("source") != source:
            continue
        found.append(one)
    return found[0] if len(found) == 1 else None


def lock_problems(lock, doc, excused):
    for table in ("patch", "replace"):
        if doc.get(table):
            yield lock, f"{lock} has a [{table}] table, and that is not allowed"
    packages = doc.get("package", [])
    if not isinstance(packages, list):
        yield lock, f"{lock} has a package list that is no list of records"
        return
    seen = set()
    for one in packages:
        if not isinstance(one, dict) or not isinstance(one.get("name"), str) or not isinstance(one.get("version"), str):
            yield lock, f"{lock} has a package that is no record with a name and a version as text"
            continue
        source = one.get("source")
        if source is not None and not isinstance(source, str):
            yield lock, f"the source of {one['name']} {one['version']} in {lock} is no text"
            continue
        key = (one["name"], one["version"], source)
        if key in seen and source is not None:
            yield lock, f"{lock} has {one['name']} {one['version']} more than once"
        seen.add(key)
        if isinstance(source, str) and (lock, one["name"], one["version"], source) not in excused:
            if source in CRATES and not HEX64.fullmatch(one["checksum"] if isinstance(one.get("checksum"), str) else ""):
                yield lock, f"the checksum of {one['name']} {one['version']} in {lock} is not a full lowercase SHA-256"
        refs = one.get("dependencies", [])
        if refs in (None, []):
            continue
        if not isinstance(refs, list):
            yield lock, f"{lock} has a dependencies field that is no list"
            continue
        good = []
        for ref in refs:
            if not isinstance(ref, str) or EDGE.fullmatch(ref) is None:
                yield lock, f"{lock} has a dependency edge that is not an exact name, version and source"
                continue
            good.append(ref)
            if resolve_edge(ref, packages) is None:
                yield lock, f"{lock} has the dependency edge {ref}, and it does not name exactly one package"
        if len(good) != len(set(good)):
            yield lock, f"{lock} has the same dependency edge more than once"


RUST_VERSION = "1.85.1"
CARGO_ARCHIVE_URL = "https://static.rust-lang.org/dist/cargo-1.85.1-x86_64-unknown-linux-gnu.tar.xz"
CARGO_ARCHIVE_SHA256 = "7373132c13e394755d15f01bda4374af59b4daef01b12a83cb3df3f3be38e289"
CARGO_PIN_SHA256 = "87e9ff02f95ea17d877e7c4eeb0f365f50fe3827f5afec132131ff3b8031a57e"
RUSTC_ARCHIVE_URL = "https://static.rust-lang.org/dist/rustc-1.85.1-x86_64-unknown-linux-gnu.tar.xz"
RUSTC_ARCHIVE_SHA256 = "92a5c532b9e87912190128704e0d65825912e3b08a6ee9203c4068d6d1df62c4"
RUSTC_PIN_SHA256 = "f8d033fd72e878ec60493788c8bffec2e6c154dcab6f0cb4c145af8ada26a7ed"

CARGO_TOOLS = (
    "/home/runner/licences-rust-1.85.1/bin/cargo",
    "/opt/licences-rust-1.85.1/bin/cargo",
    "/usr/bin/cargo",
    "/usr/local/bin/cargo",
)  # pinned places, never the PATH of the caller
CARGO_TOOLCHAINS = ()
CARGO_ALLOWED_PREFIXES = (
    "/home/runner/licences-rust-1.85.1/",
    "/opt/licences-rust-1.85.1/",
    "/usr/",
)
UNTRUSTED_CARGO_CONFIG = re.compile(r"(?:^|/)(?:\.cargo/config(?:\.toml)?|rust-toolchain(?:\.toml)?)$")
PROOF_FILES = 20000
PROOF_BYTES = 64 * 1024 * 1024
PROOF_OUTPUT = 8 * 1024 * 1024
MAX_CRATE_COMPRESSED = 16 * 1024 * 1024
MAX_CRATE_ENTRIES = 4096
MAX_CRATE_EXPANDED = 64 * 1024 * 1024


def _safe_path(path):
    """True only for a relative repository path with no traversal, NUL, or .git component."""
    if not path or path.startswith("/") or "\0" in path:
        return False
    parts = path.split("/")
    return all(part not in ("", ".", "..", ".git") for part in parts)


def audit_tree():
    """Audit git ls-tree -r -z -l --full-tree HEAD before reading any blob.

    Returns (entries, problems) where entries is a list of (path, size) for regular blobs only.
    Any non-regular entry (symlink, submodule/gitlink, unknown mode), unsafe path, or tree
    exceeding PROOF_FILES / PROOF_BYTES fails closed before blobs are read.
    """
    raw = subprocess.run(["git", "ls-tree", "-r", "-z", "-l", "--full-tree", "HEAD"], check=True, stdout=subprocess.PIPE).stdout
    entries, problems = [], []
    total_bytes = 0
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, sep, path_bytes = item.partition(b"\t")
        if not sep:
            problems.append(("HEAD", "git ls-tree returned a malformed entry"))
            continue
        path = path_bytes.decode("utf-8", errors="surrogateescape")
        if not _safe_path(path):
            problems.append((path, f"unsafe tracked path {path!r} is not allowed"))
            continue
        parts = meta.decode("ascii", errors="replace").split()
        if len(parts) != 4:
            problems.append((path, f"git ls-tree metadata for {path} is malformed"))
            continue
        mode, kind, _obj, size_text = parts
        if kind != "blob" or mode not in ("100644", "100755"):
            problems.append((path, f"{path} is a non-regular git entry ({mode} {kind}), which fails closed"))
            continue
        try:
            size = int(size_text)
        except ValueError:
            problems.append((path, f"git ls-tree size for {path} is not a number"))
            continue
        if size < 0:
            problems.append((path, f"git ls-tree size for {path} is negative"))
            continue
        entries.append((path, size))
        total_bytes += size
    if len(entries) > PROOF_FILES or total_bytes > PROOF_BYTES:
        problems.append(("HEAD", "the tracked files exceed the size or count bound before reading blobs, so nothing proves the lock file"))
    return entries, problems


def _dir_not_world_writable(path):
    """Ensure the executable and its parent directories up to root are not world-writable or in /tmp."""
    if str(path).startswith(("/tmp/", "/var/tmp/")):
        return False
    cur = path
    while True:
        try:
            st = cur.stat()
        except OSError:
            return False
        if st.st_mode & stat.S_IWOTH:
            return False
        if cur.parent == cur:
            return True
        cur = cur.parent


def cargo_tool():
    """Return verified (cargo_path, rustc_path) pair, or None.

    Uses ONLY the committed pre-published static.rust-lang.org Rust 1.85.1 SHA-256 constants
    (CARGO_PIN_SHA256 and RUSTC_PIN_SHA256), never runtime-measured env digests. Verifies BOTH
    binary digests BEFORE executing either binary, and fails closed on self-hosted runners.
    """
    if os.environ.get("RUNNER_ENVIRONMENT") == "self-hosted":
        return None
    cargo_pin = CARGO_PIN_SHA256
    rustc_pin = RUSTC_PIN_SHA256
    if not (isinstance(cargo_pin, str) and HEX64.fullmatch(cargo_pin)
            and isinstance(rustc_pin, str) and HEX64.fullmatch(rustc_pin)):
        return None
    places = []
    if explicit := os.environ.get("LICENCES_CARGO_BIN"):
        places.append(Path(explicit))
    places += [Path(place) for place in CARGO_TOOLS]
    for folder in CARGO_TOOLCHAINS:
        places += sorted(Path(folder).glob("*/bin/cargo"))
    explicit_rustc = os.environ.get("LICENCES_RUSTC_BIN")
    for place in places:
        real = place.resolve()
        real_str = str(real)
        if not any(real_str.startswith(prefix) for prefix in CARGO_ALLOWED_PREFIXES):
            continue
        if not (real.is_file() and os.access(real, os.X_OK) and _dir_not_world_writable(real)):
            continue
        rustc = Path(explicit_rustc).resolve() if explicit_rustc else (real.parent / "rustc").resolve()
        rustc_str = str(rustc)
        if not any(rustc_str.startswith(prefix) for prefix in CARGO_ALLOWED_PREFIXES):
            continue
        if not (rustc.is_file() and os.access(rustc, os.X_OK) and _dir_not_world_writable(rustc)):
            continue
        # Verify BOTH committed pre-published digests BEFORE executing either binary.
        if hashlib.sha256(real.read_bytes()).hexdigest() != cargo_pin:
            continue
        if hashlib.sha256(rustc.read_bytes()).hexdigest() != rustc_pin:
            continue
        try:
            ver = subprocess.run(
                [real_str, "--version"], capture_output=True, text=True, timeout=10,
                env={"PATH": "", "CARGO_TERM_COLOR": "never"},
            )
            rver = subprocess.run(
                [rustc_str, "--version"], capture_output=True, text=True, timeout=10,
                env={"PATH": "", "CARGO_TERM_COLOR": "never"},
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if (ver.returncode == 0 and ver.stdout.strip().startswith(f"cargo {RUST_VERSION} ")
                and rver.returncode == 0 and rver.stdout.strip().startswith(f"rustc {RUST_VERSION} ")):
            return real_str, rustc_str
    return None


def _kill_group(proc):
    """Kill the entire process group of proc and strictly reap it; raise on failed reap."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except (PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"failed to reap cargo process group {proc.pid}") from error


def _run_bounded(cmd, cwd, env, timeout=60, max_bytes=PROOF_OUTPUT):
    """Run subprocess in its own process group with production-time output bounds and strict reaping."""
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True, close_fds=True,
    )
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, "out")
    sel.register(proc.stderr, selectors.EVENT_READ, "err")
    bufs = {"out": bytearray(), "err": bytearray()}
    deadline = time.monotonic() + timeout
    exceeded = False
    try:
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_group(proc)
                raise subprocess.TimeoutExpired(cmd, timeout)
            for key, _ in sel.select(timeout=min(remaining, 0.5)):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                bufs[key.data].extend(chunk)
                if len(bufs[key.data]) > max_bytes:
                    exceeded = True
                    _kill_group(proc)
                    return None, bytes(bufs["out"]), bytes(bufs["err"]), True
        try:
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            raise
        _kill_group(proc)
        return proc.returncode, bytes(bufs["out"]), bytes(bufs["err"]), exceeded
    except BaseException:
        _kill_group(proc)
        raise
    finally:
        sel.close()
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except OSError:
                pass


def _classify_cargo_error(err_bytes):
    """Return a stable, typed refusal reason for Cargo stderr (version-independent)."""
    text = err_bytes.decode(errors="replace")
    lower = text.lower()
    if "failed to parse manifest" in lower or "failed searching for potential workspace" in lower:
        return "manifest parse failed"
    if "failed to parse lock file" in lower or "cannot update the lock file" in lower or "needs to be updated" in lower:
        return "lockfile rejected"
    if "no matching package" in lower or "offline" in lower:
        return "missing offline package"
    return "cargo metadata failed"


def _parse_metadata(out_bytes, lock, lock_doc):
    """Validate and reconcile cargo metadata JSON (packages, nodes, edges, and target/optional exclusions) against Cargo.lock."""
    try:
        answer = json.loads(out_bytes)
        pkgs = answer["packages"]
        ws_members = answer["workspace_members"]
        resolve = answer.get("resolve")
        nodes = resolve["nodes"] if isinstance(resolve, dict) else None
    except (ValueError, KeyError, TypeError):
        return None, "the frozen Cargo resolution gave no valid package graph, so nothing proves the lock file"
    if not isinstance(pkgs, list) or not pkgs or not isinstance(ws_members, list) or not ws_members or not isinstance(nodes, list) or not nodes:
        return None, "the frozen Cargo resolution returned an empty or partial package graph, so nothing proves the lock file"
    pkg_by_id = {}
    declared_conditional_names = set()
    for one in pkgs:
        if not isinstance(one, dict) or not isinstance(one.get("id"), str) or not isinstance(one.get("name"), str):
            return None, "the frozen Cargo resolution gave malformed package records"
        if one["id"] in pkg_by_id:
            return None, "the frozen Cargo resolution gave duplicate package IDs"
        pkg_by_id[one["id"]] = (one["name"], str(one["version"]), one.get("source"))
        # Record manifest-declared target-specific or optional dependency names for honest exclusion reconciliation.
        for dep in one.get("dependencies") or ():
            if isinstance(dep, dict) and isinstance(dep.get("name"), str):
                if dep.get("target") is not None or dep.get("optional") is True:
                    declared_conditional_names.add(dep["name"])
    node_by_id = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not isinstance(node.get("dependencies"), list):
            return None, "the frozen Cargo resolution gave malformed resolve nodes"
        if node["id"] in node_by_id:
            return None, "the frozen Cargo resolution gave duplicate resolve node IDs"
        node_by_id[node["id"]] = node["dependencies"]
    if set(pkg_by_id) != set(node_by_id):
        return None, "the frozen Cargo resolution package set does not match its resolve node set"
    if not set(ws_members).issubset(pkg_by_id):
        return None, "the frozen Cargo resolution omitted workspace members from its resolved graph"
    resolved = set(pkg_by_id.values())
    if len(resolved) != len(pkg_by_id):
        return None, "the frozen Cargo resolution gave duplicate package identities"
    packages = lock_doc.get("package", [])
    locked_list = [one for one in packages if isinstance(one, dict)]
    by_key = {(one.get("name"), str(one.get("version")), one.get("source")): one for one in locked_list}
    locked = set(by_key)
    if extra := sorted(resolved - locked, key=str):
        names = ", ".join(f"{name} {version}" for name, version, _ in extra[:5])
        return None, f"cargo resolves {names}, and {lock} does not have exactly these packages"
    # Verify every resolved edge in resolve.nodes is valid and declared in Cargo.lock.
    for nid, dep_ids in node_by_id.items():
        parent_key = pkg_by_id[nid]
        lock_pkg = by_key.get(parent_key, {})
        lock_targets = set()
        for ref in lock_pkg.get("dependencies") or ():
            if isinstance(ref, str):
                target = resolve_edge(ref, locked_list)
                if target is not None:
                    lock_targets.add((target.get("name"), str(target.get("version")), target.get("source")))
        for dep_id in dep_ids:
            if dep_id not in pkg_by_id:
                return None, "the frozen Cargo resolution contains an edge to an unknown package ID"
            dep_key = pkg_by_id[dep_id]
            if dep_key not in lock_targets:
                return None, f"cargo resolves edge {parent_key[0]} -> {dep_key[0]} {dep_key[1]} missing from {lock}"
    # Reconcile locked - resolved: local packages must be resolved; any excluded external package
    # must be explained by a manifest-declared target-specific or optional dependency (or transitive
    # dependency thereof in Cargo.lock), never an unaccounted or orphan lock entry.
    missing = locked - resolved
    if missing:
        missing_local = sorted((n, v) for n, v, s in missing if s is None)
        if missing_local:
            names = ", ".join(f"{n} {v}" for n, v in missing_local[:5])
            return None, f"{lock} has local package {names} not resolved by cargo"
        # Seed explained exclusions only from conditional (target/optional) dependencies of resolved packages.
        explained = set()
        stack = []
        for rkey in resolved:
            cur = by_key.get(rkey)
            if not cur:
                continue
            for ref in cur.get("dependencies") or ():
                if isinstance(ref, str):
                    target = resolve_edge(ref, locked_list)
                    if target is not None:
                        tkey = (target.get("name"), str(target.get("version")), target.get("source"))
                        if tkey in missing and target.get("name") in declared_conditional_names and tkey not in explained:
                            explained.add(tkey)
                            stack.append(tkey)
        while stack:
            cur = by_key.get(stack.pop())
            if not cur:
                continue
            for ref in cur.get("dependencies") or ():
                if isinstance(ref, str):
                    target = resolve_edge(ref, locked_list)
                    if target is not None:
                        tkey = (target.get("name"), str(target.get("version")), target.get("source"))
                        if tkey in missing and tkey not in explained:
                            explained.add(tkey)
                            stack.append(tkey)
        unaccounted = sorted(missing - explained, key=str)
        if unaccounted:
            names = ", ".join(f"{name} {version}" for name, version, _ in unaccounted[:5])
            return None, f"{lock} has unreferenced package {names} not resolved by cargo"
    return resolved, None


def verify_crate_archive(archive_bytes, expected_sha256, expected_name, expected_version):
    """Verify a .crate gzipped tar archive's exact SHA-256 and extract regular files with strict bounds.

    Enforces compressed-size bound, exact SHA-256 before decompression, entry-count bound,
    streaming expanded-byte decompression-bomb guard, duplicate-member rejection, link rejection,
    and path-traversal rejection. Returns (files_dict, error).
    """
    if len(archive_bytes) > MAX_CRATE_COMPRESSED:
        return None, f"crate archive for {expected_name} {expected_version} exceeds compressed size bound"
    actual_sha = hashlib.sha256(archive_bytes).hexdigest()
    if actual_sha != expected_sha256:
        return None, f"crate archive SHA-256 mismatch for {expected_name} {expected_version}"
    import io
    extracted = {}
    prefix = f"{expected_name}-{expected_version}/"
    entry_count = 0
    total_expanded = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
            for member in tf:
                entry_count += 1
                if entry_count > MAX_CRATE_ENTRIES:
                    return None, f"crate archive for {expected_name} {expected_version} exceeds entry count bound"
                if member.isdir():
                    continue
                if member.issym() or member.islnk() or not member.isfile():
                    return None, f"crate archive for {expected_name} {expected_version} contains non-regular entry {member.name!r}"
                if not member.name.startswith(prefix):
                    return None, f"crate archive entry {member.name!r} escapes {prefix}"
                rel = member.name[len(prefix):]
                if not _safe_path(rel):
                    return None, f"crate archive entry {rel!r} is an unsafe path"
                if rel in extracted:
                    return None, f"crate archive for {expected_name} {expected_version} contains duplicate entry {rel!r}"
                remaining = MAX_CRATE_EXPANDED - total_expanded
                if member.size < 0 or member.size > remaining:
                    return None, f"crate archive for {expected_name} {expected_version} exceeds expanded size bound"
                fobj = tf.extractfile(member)
                if fobj is None:
                    return None, f"cannot read crate archive entry {rel!r}"
                data = fobj.read(remaining + 1)
                if len(data) > remaining:
                    return None, f"crate archive for {expected_name} {expected_version} exceeds expanded size bound"
                total_expanded += len(data)
                extracted[rel] = data
    except (tarfile.TarError, OSError, EOFError) as error:
        return None, f"crate archive for {expected_name} {expected_version} is unreadable ({type(error).__name__})"
    if "Cargo.toml" not in extracted:
        return None, f"crate archive for {expected_name} {expected_version} has no Cargo.toml"
    return extracted, None


def verify_vendor_crate(path, doc, folder, lock_docs, tracked):
    """Verify a vendored crate's .cargo-checksum.json, exact full file inventory, and matching Cargo.lock entry.

    Returns (matched_lock, key, verified_files, error). Rejects any unlisted file under folder.
    """
    checksum_path = f"{folder}/.cargo-checksum.json" if folder else ".cargo-checksum.json"
    if checksum_path not in tracked:
        return None, None, None, None  # not claiming to be vendored
    try:
        meta = json.loads(as_bytes(tracked[checksum_path]).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, None, None, f"{checksum_path} is not valid UTF-8 JSON"
    if not isinstance(meta, dict):
        return None, None, None, f"{checksum_path} is not a JSON object"
    pkg_hash = meta.get("package")
    files_map = meta.get("files")
    if not isinstance(pkg_hash, str) or not HEX64.fullmatch(pkg_hash):
        return None, None, None, f"{checksum_path} has no valid lowercase SHA-256 package checksum"
    if not isinstance(files_map, dict) or "Cargo.toml" not in files_map:
        return None, None, None, f"{checksum_path} has no valid files inventory covering Cargo.toml"
    prefix = f"{folder}/" if folder else ""
    actual_rels = set()
    for tracked_path in tracked:
        if tracked_path == checksum_path:
            continue
        if tracked_path.startswith(prefix):
            actual_rels.add(tracked_path[len(prefix):])
    listed_rels = set()
    verified_files = {}
    for rel, expected in files_map.items():
        if not isinstance(rel, str) or not _safe_path(rel) or not isinstance(expected, str) or not HEX64.fullmatch(expected):
            return None, None, None, f"{checksum_path} has an invalid file entry {rel!r}"
        full = f"{prefix}{rel}"
        if full not in tracked:
            return None, None, None, f"{checksum_path} lists {rel}, which is missing from the repository"
        raw_bytes = as_bytes(tracked[full])
        if hashlib.sha256(raw_bytes).hexdigest() != expected:
            return None, None, None, f"{checksum_path} digest mismatch for {full}"
        listed_rels.add(rel)
        verified_files[rel] = raw_bytes
    if extra_files := sorted(actual_rels - listed_rels):
        return None, None, None, f"{checksum_path} does not cover unlisted file(s): {', '.join(extra_files[:5])}"
    pkg = doc.get("package")
    if not isinstance(pkg, dict) or not isinstance(pkg.get("name"), str) or not isinstance(pkg.get("version"), str):
        return None, None, None, f"{path} has no package name/version for vendor verification"
    name, version = pkg["name"], pkg["version"]
    def _lock_rank(item):
        lf = folder_of(item[0])
        is_prefix = (lf == "" or folder == lf or folder.startswith(lf + "/"))
        return (0 if is_prefix else 1, -len(lf), item[0])
    for lock, ldoc in sorted(lock_docs.items(), key=_lock_rank):
        for one in ldoc.get("package", []) if isinstance(ldoc, dict) else ():
            if (isinstance(one, dict) and one.get("name") == name and str(one.get("version")) == version
                    and one.get("checksum") == pkg_hash and isinstance(one.get("source"), str)):
                return lock, (name, version, one["source"]), verified_files, None
    return None, None, None, f"{path} has {checksum_path}, but no tracked Cargo.lock verifies {name} {version} with checksum {pkg_hash}"


def frozen_proof(root, tracked, lock, lock_doc, verified_vendors=None):
    """Does the pre-published pinned cargo+rustc, offline in a hermetic environment, resolve exactly what Cargo.lock says?

    Checks bounds first, requires committed pre-published Cargo+rustc SHA-256 pins (passing explicit RUSTC),
    rejects untrusted tracked configs, enforces real .crate archive authenticity over local vendor copies
    whenever LICENCES_CARGO_CACHE is configured, runs with empty PATH and isolated HOME/CARGO_HOME/TMPDIR
    in its own process group with strict reaping, and reconciles complete package/node/edge graphs.
    """
    if len(tracked) > PROOF_FILES or sum(len(as_bytes(one)) for one in tracked.values()) > PROOF_BYTES:
        return None, "the tracked files are too many for the frozen resolution, so nothing proves the lock file"
    pair = cargo_tool()
    if pair is None:
        return None, "there is no pinned cargo for the frozen resolution, so nothing proves the lock file"
    tool, rustc_tool = pair
    for file in tracked:
        if not _safe_path(file):
            return None, f"unsafe tracked path {file!r} is not allowed for the frozen resolution"
        if UNTRUSTED_CARGO_CONFIG.search(file):
            return None, f"{file}: untrusted Cargo or toolchain config in repository is not allowed for the frozen resolution"
    with tempfile.TemporaryDirectory(prefix="cargo-proof-") as tmp:
        dest = Path(tmp) / "tree"
        home = Path(tmp) / "home"
        cargo_home = home / ".cargo"
        iso_tmp = Path(tmp) / "tmp"
        cargo_home.mkdir(parents=True)
        iso_tmp.mkdir()
        for file, data in tracked.items():
            target = dest / file
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(as_bytes(data))
        run_at = dest / root if root else dest
        if not (run_at / CARGO).is_file():
            return None, "no Cargo.toml at the owning workspace for the frozen resolution"
        # Map local verified_vendors by (name, version, source) so archive provenance can validate & govern them.
        local_vendors = {}
        for vfolder, vname, vver, vsource, vfiles in (verified_vendors or ()):
            local_vendors[(vname, vver, vsource)] = (vfolder, vfiles)
        sources_dirs = {}
        vendor_root = Path(tmp) / "verified-vendor"
        archive_governed = set()
        if cache_env := os.environ.get("LICENCES_CARGO_CACHE"):
            cache_dir = Path(cache_env)
            if not cache_dir.is_dir():
                return None, "LICENCES_CARGO_CACHE is not a readable directory"
            for one in lock_doc.get("package", []) if isinstance(lock_doc, dict) else ():
                if not isinstance(one, dict) or one.get("source") not in CRATES:
                    continue
                cname, cver, csum = one.get("name"), str(one.get("version")), one.get("checksum")
                if not (isinstance(cname, str) and isinstance(csum, str) and HEX64.fullmatch(csum)):
                    continue
                archive = cache_dir / f"{cname}-{cver}.crate"
                if not archive.is_file():
                    return None, f"verified crate archive missing from cache for {cname} {cver}"
                extracted, aerr = verify_crate_archive(archive.read_bytes(), csum, cname, cver)
                if aerr:
                    return None, aerr
                vsource = one["source"]
                key = (cname, cver, vsource)
                # If a local vendor copy also exists, every path and byte MUST match the verified archive.
                if key in local_vendors:
                    _, lv_files = local_vendors[key]
                    if lv_files != extracted:
                        return None, f"vendored {cname} {cver} differs from verified crate archive"
                src_tag = hashlib.sha256(vsource.encode()).hexdigest()[:12]
                vendor_root.mkdir(exist_ok=True)
                src_dir = vendor_root / f"src-{src_tag}"
                src_dir.mkdir(exist_ok=True)
                vdest = src_dir / f"{cname}-{cver}-{src_tag}"
                if vdest.exists():
                    return None, f"duplicate vendored destination for {cname} {cver} ({vsource})"
                vdest.mkdir()
                fhashes = {}
                for rel, raw_bytes in extracted.items():
                    out_f = vdest / rel
                    out_f.parent.mkdir(parents=True, exist_ok=True)
                    out_f.write_bytes(raw_bytes)
                    fhashes[rel] = hashlib.sha256(raw_bytes).hexdigest()
                (vdest / ".cargo-checksum.json").write_text(json.dumps({"files": fhashes, "package": csum}))
                sources_dirs[vsource] = src_dir
                archive_governed.add(key)
        # Mount remaining verified local vendors (when archive cache is not configured for that source).
        for (vname, vver, vsource), (vfolder, vfiles) in local_vendors.items():
            if (vname, vver, vsource) in archive_governed:
                continue
            src_tag = hashlib.sha256(vsource.encode()).hexdigest()[:12]
            vendor_root.mkdir(exist_ok=True)
            src_dir = vendor_root / f"src-{src_tag}"
            src_dir.mkdir(exist_ok=True)
            vdest = src_dir / f"{vname}-{vver}-{src_tag}"
            if vdest.exists():
                return None, f"duplicate vendored destination for {vname} {vver} ({vsource})"
            vdest.mkdir()
            for rel, raw_bytes in vfiles.items():
                out_f = vdest / rel
                out_f.parent.mkdir(parents=True, exist_ok=True)
                out_f.write_bytes(raw_bytes)
            chk_path = f"{vfolder}/.cargo-checksum.json" if vfolder else ".cargo-checksum.json"
            (vdest / ".cargo-checksum.json").write_bytes(as_bytes(tracked[chk_path]))
            sources_dirs[vsource] = src_dir
        if sources_dirs:
            cfg_lines = []
            crates_io_written = False
            for vsource, sdir in sorted(sources_dirs.items()):
                tag = sdir.name
                if vsource == CRATES[0]:
                    if not crates_io_written:
                        cfg_lines += ['[source.crates-io]', f'replace-with = "{tag}"', f'[source."{tag}"]', f'directory = "{sdir}"']
                        crates_io_written = True
                elif vsource in CRATES:
                    continue
                else:
                    cfg_lines += [f'[source."{vsource}"]', f'registry = "{vsource}"', f'replace-with = "{tag}"',
                                  f'[source."{tag}"]', f'directory = "{sdir}"']
            if cfg_lines:
                (cargo_home / "config.toml").write_text("\n".join(cfg_lines) + "\n")
        # Hermetic environment: empty PATH, exact verified RUSTC, isolated HOME/CARGO_HOME/TMPDIR, no host secrets.
        env = {
            "PATH": "",
            "HOME": str(home),
            "CARGO_HOME": str(cargo_home),
            "TMPDIR": str(iso_tmp),
            "RUSTC": rustc_tool,
            "CARGO_NET_OFFLINE": "true",
            "CARGO_TERM_COLOR": "never",
            "CARGO_BUILD_RUSTC_WRAPPER": "",
            "CARGO_BUILD_RUSTC_WORKSPACE_WRAPPER": "",
            "RUSTC_WRAPPER": "",
            "RUSTC_WORKSPACE_WRAPPER": "",
            "HTTP_PROXY": "",
            "HTTPS_PROXY": "",
            "NO_PROXY": "*",
        }
        try:
            rc, out_bytes, err_bytes, exceeded = _run_bounded(
                [tool, "metadata", "--locked", "--offline", "--format-version", "1"],
                cwd=run_at, env=env, timeout=60, max_bytes=PROOF_OUTPUT,
            )
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            return None, f"the frozen Cargo resolution did not finish ({type(error).__name__})"
        if exceeded:
            return None, "the frozen Cargo resolution answered too much, so nothing proves the lock file"
        if rc != 0:
            return None, f"the frozen locked Cargo resolution failed ({_classify_cargo_error(err_bytes)})"
        return _parse_metadata(out_bytes, lock, lock_doc)


def cargo_findings(tomls, locks, excused, tracked=None):
    tracked = {**tomls, **locks} if tracked is None else tracked
    docs, bad = parse(tomls)
    lock_docs, lock_bad = parse(locks)
    yield from bad
    yield from lock_bad
    for lock, doc in lock_docs.items():
        yield from lock_problems(lock, doc, excused)
    owned = set()
    proved = {}
    vendor_candidates = []
    verified_by_lock = {}
    seen_vendor_keys = {}
    for path, doc in sorted(docs.items()):
        folder = folder_of(path)
        found, _ = owners(path, doc, docs)
        owner = found[0] if found else folder
        if lock_name(owner) not in locks:
            vlock, vkey, vfiles, verr = verify_vendor_crate(path, doc, folder, lock_docs, tracked)
            if verr is not None:
                yield path, verr
            elif vlock is not None:
                collision_key = (vlock, vkey)
                if collision_key in seen_vendor_keys:
                    yield path, f"{path} collides with {seen_vendor_keys[collision_key]} for {vkey[0]} {vkey[1]} ({vkey[2]})"
                else:
                    seen_vendor_keys[collision_key] = path
                    vendor_candidates.append((path, vlock, vkey))
                    verified_by_lock.setdefault(vlock, []).append((folder, vkey[0], vkey[1], vkey[2], vfiles))
    for path, doc in sorted(docs.items()):
        yield from manifest_problems(path, doc, docs, tomls, locks, lock_docs, owned, proved, tracked, verified_by_lock)
    for path, vlock, vkey in vendor_candidates:
        if vlock not in proved:
            yield path, f"{path} is vendored for {vlock}, which has no proved owning workspace"
        elif proved[vlock] is not None and vkey not in proved[vlock]:
            yield path, f"{path} is vendored for {vlock}, but frozen resolution did not reach {vkey[0]} {vkey[1]}"
    for lock, doc in lock_docs.items():
        packages = doc.get("package", [])
        if not isinstance(packages, list):
            continue
        for one in packages:
            if not isinstance(one, dict) or one.get("source") is not None:
                continue
            name, version = one.get("name"), one.get("version")
            if isinstance(name, str) and isinstance(version, str) and (lock, name, version) not in owned:
                yield lock, f"{lock} has {name} {version} with no source, and no tracked manifest owns it"


def manifest_problems(path, doc, docs, tomls, locks, lock_docs, owned, proved, tracked, verified_by_lock=None):
    for table in ("patch", "replace"):
        if doc.get(table):
            yield path, f"it has a [{table}] table, and that is not allowed"
    found, why = owners(path, doc, docs)
    if why:
        yield path, why
        return
    if len(found) > 1:
        yield path, f"{path} belongs to more than one workspace, and that is ambiguous"
        return
    folder = folder_of(path)
    owner = found[0] if found else folder
    lock = lock_name(owner)
    child = lock_name(folder)
    member_of_parent = bool(found) and found[0] != folder
    if member_of_parent and child in locks and child != lock:
        yield path, f"{child} does not replace the {LOCK} of the owning workspace"
        return
    if lock not in locks:
        checksum_path = f"{folder}/.cargo-checksum.json" if folder else ".cargo-checksum.json"
        if checksum_path not in tracked:
            yield path, f"the owning workspace of {path} has no {lock}"
        return
    pkg = doc.get("package")
    if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and isinstance(pkg.get("version"), str):
        owned.add((lock, pkg["name"], pkg["version"]))
    elif not isinstance(doc.get("workspace"), dict):
        yield path, f"{path} names no package and no workspace"
    ldoc = lock_docs.get(lock)
    if not isinstance(ldoc, dict):
        return
    packages = ldoc.get("package", [])
    if not isinstance(packages, list):
        return
    local = None
    if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) and isinstance(pkg.get("version"), str):
        own = [one for one in packages if isinstance(one, dict) and "source" not in one
               and one.get("name") == pkg["name"] and one.get("version") == pkg["version"]]
        if len(own) == 1:
            local = own[0]
        else:
            yield path, f"{lock} has {len(own)} packages of our own named {pkg['name']} {pkg['version']}, and exactly one must be there"
    for name, spec in deps_of(doc):
        if isinstance(spec, str):
            spec = {"version": spec}
        if not isinstance(spec, dict):
            yield path, f"the dependency {name} is no version and no table"
            continue
        if "git" in spec:
            yield path, f"{name} names a git source, and that is not crates.io"
            continue
        if "path" in spec:
            place = inside(folder, spec.get("path"))
            if place is None or manifest_name(place) not in docs:
                yield path, f"the path dependency {name} does not lead to a tracked Cargo.toml inside the repository"
            continue
        if local is None:
            continue
        real = spec.get("package") if isinstance(spec.get("package"), str) else name
        refs = local.get("dependencies", [])
        if not isinstance(refs, list):
            yield path, f"{lock} has no dependency list for our package"
            continue
        matched = []
        for ref in refs:
            match = EDGE.fullmatch(ref) if isinstance(ref, str) else None
            if match and match.group("name") == real:
                matched.append(ref)
        if not matched:
            yield path, f"{lock} does not say that our package depends on {real}"
    if lock not in proved:
        vendors = (verified_by_lock or {}).get(lock)
        resolved, why = frozen_proof(owner, tracked, lock, ldoc, verified_vendors=vendors)
        proved[lock] = resolved
        if why:
            yield path, why


def with_cargo(paths, files, locks, entries, base, tree_entries=None, tree_problems=None):
    """Add Cargo findings. Fails closed on tree_problems before reading any blob."""
    if tree_problems:
        for path, why in tree_problems:
            if path in files:
                inside, before = files[path]
                files[path] = inside, f"{before}; {why}"
            else:
                files[path] = b"", why
        return files
    tomls = {path: content(path) for path in paths if path.rsplit("/", 1)[-1] == "Cargo.toml"}
    cargo_locks = {path: content(path) for path in locks if path.rsplit("/", 1)[-1] == "Cargo.lock"}
    if not tomls and not cargo_locks:
        return files
    tracked = {path: content(path) for path in paths if path and not path.endswith("/")}
    excused = {(what[1], what[2], what[3], what[4][len("UNKNOWN, from "):]) for what in entries
               if what[0] == "library" and isinstance(what[4], str) and what[4].startswith("UNKNOWN, from ")
               and base.get(what) == entries[what]}
    for path, why in cargo_findings(tomls, cargo_locks, excused, tracked):
        if path in files:
            inside, before = files[path]
            files[path] = inside, f"{before}; {why}"
        else:
            files[path] = content(path), why
    return files

def needs(files, known):
    """Everything that is red without an exception: what the entry has to be for, and the sentence."""
    for path, (inside, why) in files.items():
        checksum = hashlib.sha256(inside).hexdigest()
        yield ("file", path, checksum), f"{path}: {why}. Its SHA-256 is {checksum}"
    for lock, libraries in known.items():
        for one in libraries:
            what, name = ("library", lock, one.name, one.version), f"{one.name} {one.version}"
            if one.where is not None:
                sentence = f"{lock}: {name} comes from somewhere else ({one.where}), so nobody knows its licence"
                yield (*what, f"UNKNOWN, from {one.where}"), sentence  # another place is another library
            elif not one.licences or "UNKNOWN" in one.licences + one.violations:
                yield (*what, "UNKNOWN"), f"{lock}: nobody knows the licence of {name}"
            for licence in [*one.violations, *one.licences]:
                # osv-scanner takes no pair with WITH on its list, so for those only ours counts
                believed = " WITH " in licence or licence not in one.violations
                if licence != "UNKNOWN" and not (believed and is_good(licence)):
                    yield (*what, licence), f"{lock}: {name} has the licence {licence}, and that is not on the list"


def judge(needed, entries, base):
    """The sentences that stay red, because no entry is for them, or because it does not count yet."""
    for what, sentence in needed.items():
        if what not in entries:
            yield sentence
        elif entries[what] != base.get(what):
            yield f"{sentence}. The entry for it is new here. It counts as soon as the base has it"


def waiting(entries):
    """For each of these entries that nothing needs: whether it is red, and the sentence."""
    today = datetime.date.today()
    for what, entry in entries.items():
        until, name = entry["waits_until"], f"{LIST}: the entry for {' '.join(what[1:])}"
        if until < today:
            yield True, f"{name} is not needed. Delete it"
        elif until > today + datetime.timedelta(days=30):
            yield True, f"{name} may wait for 30 days at most"
        else:
            yield False, f"{name} waits until {until}"


def summary(known, checksum):
    """One line for each lock file, and one for the program that has looked at them."""
    for lock, libraries in known.items():
        count = Counter(licence for one in libraries for licence in set(one.licences) or {"UNKNOWN"})
        yield ", ".join([f"{lock}: {len(libraries)} libraries", *(f"{licence} {number}" for licence, number in sorted(count.items()))])
    if known:
        yield f"osv-scanner {lock_files.VERSION}, SHA-256 {checksum}"


def show(line):
    """Prints a line as it is meant. A name in it can come from anywhere, and it brings no line, no colour and no command."""
    line = "".join(sign if sign.isprintable() else ascii(sign)[1:-1] for sign in line)
    print(line.replace("##[", "## [").replace("::", ": :"))  # GitHub takes both for the beginning of a command


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scanner", default=lock_files.ADDRESS, help="only for the tests")
    parser.add_argument("--sha256", default=lock_files.CHECKSUM, help="only for the tests")
    given = parser.parse_args()
    tree_entries, tree_problems = audit_tree()
    if tree_problems:
        for path, why in tree_problems:
            show(f"RED: {path}: {why}")
        return True
    paths = [path for path, _ in tree_entries]
    locks, others = lock_files.sort_files(paths)
    known, red = lock_files.look_at({path: content(path) for path in locks}, LICENCES, given.scanner, given.sha256)
    files = unread(paths, others, [path for path in locks if known.get(path) != []])  # a lock file without a library fixes nothing
    lines = [] if locks or files else ["no lock file, and no manifest that names a library"]
    entries, why = read_list("HEAD")
    if why is not None:
        red.append(f"{LIST} is not right: {why}")
    # GitHub shows a pull request as if it were merged, so there the base is the first parent. The base of main is main itself.
    base, _ = read_list("HEAD^1" if os.environ.get("GITHUB_REF", "").startswith("refs/pull/") else "HEAD")
    files = with_cargo(paths, files, locks, entries, base, tree_entries, tree_problems)
    needed = dict(needs(files, known))
    red += judge(needed, entries, base)
    nobody_knows = {("library", lock) for lock in locks if lock not in known}
    for is_red, sentence in waiting({what: one for what, one in entries.items() if what not in needed and what[:2] not in nobody_knows}):
        (red if is_red else lines).append(sentence)
    for line in [*(f"RED: {one}" for one in red), *lines, *summary(known, given.sha256)]:
        show(line)
    return bool(red)


if __name__ == "__main__":
    sys.exit(main())
