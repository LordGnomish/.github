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
import resource
import selectors
import signal
import stat
import tarfile
import subprocess
import sys
import time
import tomllib
import uuid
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
TOOLCHAIN_TREE_SHA256 = "e71ff94c27eebac8ad471a2db1ef47c73e60dbdde33e01d62d0eda47d8a2d9f5"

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
MAX_TOTAL_EXTRACTED = 128 * 1024 * 1024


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


def verify_toolchain_tree(root):
    """Hash every binary, library, and symlink under root/{bin,lib} and verify against committed TOOLCHAIN_TREE_SHA256."""
    if not TOOLCHAIN_TREE_SHA256:
        return False
    root = Path(root).resolve()
    h = hashlib.sha256()
    for sub in ("bin", "lib"):
        base = root / sub
        if not base.exists():
            return False
        for p in sorted(base.rglob("*"), key=lambda x: x.relative_to(root).as_posix()):
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                h.update(f"L\0{rel}\0{os.readlink(p)}\n".encode())
            elif p.is_file():
                try:
                    with open(p, "rb") as f:
                        fh = hashlib.file_digest(f, "sha256").hexdigest()
                except OSError:
                    return False
                h.update(f"F\0{rel}\0{fh}\n".encode())
    return h.hexdigest() == TOOLCHAIN_TREE_SHA256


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
        if not verify_toolchain_tree(real.parent.parent):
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


_BWRAP_PATH_CACHE = None
_DOCKER_PATH_CACHE = None


def _bwrap_path():
    """Return verified /usr/bin/bwrap path (cached per process), or None if unavailable."""
    global _BWRAP_PATH_CACHE
    if _BWRAP_PATH_CACHE is not None:
        return _BWRAP_PATH_CACHE or None
    for cand in ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"):
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            try:
                probe = subprocess.run(
                    [cand, "--ro-bind", "/usr", "/usr", "--ro-bind", "/lib", "/lib",
                     "--ro-bind-try", "/lib64", "/lib64", "--ro-bind", "/bin", "/bin",
                     "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                     "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
                     "--die-with-parent", "--", "/bin/true"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=5, check=False,
                )
                if probe.returncode == 0:
                    _BWRAP_PATH_CACHE = cand
                    return cand
            except (OSError, subprocess.SubprocessError):
                pass
    _BWRAP_PATH_CACHE = ""
    return None


_SCRATCH_CONFIG_EXACT = {
    "Hostname": ("",),
    "Domainname": ("",),
    "User": ("",),
    "AttachStdin": (False,),
    "AttachStdout": (False,),
    "AttachStderr": (False,),
    "Tty": (False,),
    "OpenStdin": (False,),
    "StdinOnce": (False,),
    "Env": (None, [], ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]),
    "Cmd": (None, []),
    "Image": ("",),
    "Volumes": (None, {}),
    "WorkingDir": ("", "/"),
    "Entrypoint": (None, []),
    "OnBuild": (None, []),
    "Labels": (None, {}),
}
_SCRATCH_CONFIG_OPTIONAL = {"ArgsEscaped": (False, None)}


def _verify_scratch_image_config(obj, expected_id):
    """Verify exact complete immutable local-only FROM-scratch image metadata against observed Docker schema.

    Requires exact Id, RootFS in ({'Type':'layers'}, {'Type':'layers','Layers':None}, {'Type':'layers','Layers':[]}),
    RepoDigests == [], and EVERY required Config field present with its exact benign empty/default value.
    Rejects empty Config {}, missing fields, unknown fields, and any non-default executable-affecting value.
    """
    if not isinstance(obj, dict) or obj.get("Id") != expected_id:
        return False
    rootfs = obj.get("RootFS")
    if rootfs not in ({"Type": "layers"}, {"Type": "layers", "Layers": None}, {"Type": "layers", "Layers": []}):
        return False
    if "RepoDigests" not in obj or obj["RepoDigests"] != []:
        return False
    cfg = obj.get("Config")
    if not isinstance(cfg, dict):
        return False
    allowed_keys = set(_SCRATCH_CONFIG_EXACT) | set(_SCRATCH_CONFIG_OPTIONAL)
    if not set(_SCRATCH_CONFIG_EXACT).issubset(cfg) or not set(cfg).issubset(allowed_keys):
        return False
    for key, valid_vals in _SCRATCH_CONFIG_EXACT.items():
        val = cfg[key]
        if not any(type(val) is type(v) and val == v for v in valid_vals):
            return False
    for key, valid_vals in _SCRATCH_CONFIG_OPTIONAL.items():
        if key in cfg:
            val = cfg[key]
            if not any(type(val) is type(v) and val == v for v in valid_vals):
                return False
    return True


def _docker_path():
    """Return verified (docker_bin, immutable_scratch_image_id) or None.

    Rejects mutable tags; requires LICENCES_SANDBOX_IMAGE_ID=sha256:<64hex>, verifies exact
    FROM-scratch image config (zero layers, no RepoDigests, empty Entrypoint/Cmd/Env/User/Volumes/OnBuild)
    with an isolated empty DOCKER_CONFIG, and probes with --pull=never.
    """
    global _DOCKER_PATH_CACHE
    if _DOCKER_PATH_CACHE is not None:
        return _DOCKER_PATH_CACHE or None
    img_id = os.environ.get("LICENCES_SANDBOX_IMAGE_ID", "")
    if not (img_id.startswith("sha256:") and HEX64.fullmatch(img_id[7:])):
        _DOCKER_PATH_CACHE = ""
        return None
    for cand in ("/usr/bin/docker", "/usr/local/bin/docker"):
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            with tempfile.TemporaryDirectory(prefix="dcfg-probe-") as dcfg:
                denv = {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": dcfg}
                try:
                    insp = subprocess.run(
                        [cand, "image", "inspect", "--format", "{{json .}}", img_id],
                        env=denv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, check=False,
                    )
                    if insp.returncode != 0:
                        continue
                    obj = json.loads(insp.stdout)
                    if not _verify_scratch_image_config(obj, img_id):
                        continue
                    probe = subprocess.run(
                        [cand, "run", "--rm", "--init", "--pull=never", "--network=none", "--read-only",
                         "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
                         "--memory=512m", "--cpus=1",
                         "-v", "/usr:/usr:ro", "-v", "/lib:/lib:ro", "-v", "/lib64:/lib64:ro",
                         "-v", "/bin:/bin:ro", img_id, "/bin/true"],
                        env=denv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        timeout=15, check=False,
                    )
                    if probe.returncode == 0:
                        _DOCKER_PATH_CACHE = (cand, img_id)
                        return _DOCKER_PATH_CACHE
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
    _DOCKER_PATH_CACHE = ""
    return None


def _os_confinement_cmd(cmd, cwd, env, ro_binds=(), rw_bind=None, dcfg_dir=None):
    """Wrap cmd in mandatory OS confinement (bwrap or immutable local-only FROM-scratch Docker).

    Returns (full_cmd, spawn_env, docker_cleanup_tuple_or_None).
    """
    rw_path = str(Path(rw_bind if rw_bind is not None else cwd).resolve())
    cwd_path = str(Path(cwd).resolve())
    bwrap = _bwrap_path()
    if bwrap:
        args = [
            bwrap,
            "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/lib", "/lib",
            "--ro-bind-try", "/lib64", "/lib64",
            "--ro-bind", "/bin", "/bin",
            "--proc", "/proc",
            "--dev", "/dev",
            "--tmpfs", "/tmp",
        ]
        seen_ro = {"/usr", "/lib", "/lib64", "/bin"}
        for rpath in ro_binds:
            rp = str(Path(rpath).resolve())
            if rp not in seen_ro:
                args += ["--ro-bind", rp, rp]
                seen_ro.add(rp)
        args += [
            "--bind", rw_path, rw_path,
            "--chdir", cwd_path,
            "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--die-with-parent",
            "--",
            *cmd,
        ]
        return args, env, None
    docker_info = _docker_path()
    if docker_info:
        docker_bin, img_id = docker_info
        cname = f"licences-sbx-{uuid.uuid4().hex[:16]}"
        args = [
            docker_bin, "run", "--rm", "--init", "--pull=never",
            "--name", cname,
            "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=64", "--memory=512m", "--cpus=1",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", "/usr:/usr:ro",
            "-v", "/lib:/lib:ro",
            "-v", "/lib64:/lib64:ro",
            "-v", "/bin:/bin:ro",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
        ]
        seen_ro = {"/usr", "/lib", "/lib64", "/bin"}
        for rpath in ro_binds:
            rp = str(Path(rpath).resolve())
            if rp not in seen_ro:
                args += ["-v", f"{rp}:{rp}:ro"]
                seen_ro.add(rp)
        args += ["-v", f"{rw_path}:{rw_path}:rw", "-w", cwd_path]
        for k, v in sorted((env or {}).items()):
            args += ["-e", f"{k}={v}"]
        args += [img_id, *cmd]
        host_env = {"PATH": "/usr/bin:/bin", "DOCKER_CONFIG": str(dcfg_dir)}
        return args, host_env, (docker_bin, cname, host_env)
    raise RuntimeError("mandatory OS confinement (bwrap or immutable local-only FROM-scratch Docker) is unavailable")


def _child_rlimits(timeout):
    """Apply OS process-group isolation and POSIX rlimits before exec. Fails closed on any rlimit error."""
    os.setsid()
    limits = [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 64 * 1024 * 1024),
        (resource.RLIMIT_CPU, int(timeout) + 10),
        (resource.RLIMIT_NOFILE, 512),
    ]
    for kind, want in limits:
        soft, hard = resource.getrlimit(kind)
        cap = want if hard == resource.RLIM_INFINITY else min(want, hard)
        resource.setrlimit(kind, (cap, cap))


def _reap_container(docker_cleanup, budget_sec=15.0):
    """Force-terminate and independently verify nonexistence of any daemon-managed container under a strict monotonic deadline.

    Never exceeds the remaining monotonic budget on any subprocess timeout or sleep, and checks the deadline
    after every subprocess call including successful nonexistence inspect. Fails closed on any error or timeout.
    """
    if not docker_cleanup:
        return
    docker_bin, cname, host_env = docker_cleanup
    deadline = time.perf_counter() + budget_sec
    while True:
        rem = deadline - time.perf_counter()
        if rem <= 0:
            raise RuntimeError(f"container {cname} survived forced cleanup within {budget_sec:.1f}s deadline")
        try:
            rm = subprocess.run(
                [docker_bin, "rm", "-f", cname],
                env=host_env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=min(5.0, rem), check=False,
            )
        except subprocess.TimeoutExpired as err:
            raise RuntimeError(f"container cleanup timed out for {cname}") from err
        if time.perf_counter() > deadline:
            raise RuntimeError(f"container {cname} cleanup exceeded {budget_sec:.1f}s deadline")
        if rm.returncode != 0 and "No such container" not in rm.stderr and "already in progress" not in rm.stderr:
            raise RuntimeError(f"container cleanup failed for {cname}: {rm.stderr.strip() or f'exit {rm.returncode}'}")
        rem = deadline - time.perf_counter()
        if rem <= 0:
            raise RuntimeError(f"container {cname} nonexistence unverified within {budget_sec:.1f}s deadline")
        try:
            insp = subprocess.run(
                [docker_bin, "container", "inspect", cname],
                env=host_env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=min(5.0, rem), check=False,
            )
        except subprocess.TimeoutExpired as err:
            raise RuntimeError(f"container inspect timed out for {cname}") from err
        if time.perf_counter() > deadline:
            raise RuntimeError(f"container {cname} nonexistence verification exceeded {budget_sec:.1f}s deadline")
        if insp.returncode != 0 and "No such container" in insp.stderr:
            return  # verified nonexistence within monotonic deadline
        if insp.returncode != 0:
            raise RuntimeError(f"container nonexistence unverified for {cname}: {insp.stderr.strip() or f'exit {insp.returncode}'}")
        sleep_for = min(0.15, deadline - time.perf_counter())
        if sleep_for <= 0:
            raise RuntimeError(f"container {cname} survived forced cleanup within {budget_sec:.1f}s deadline")
        time.sleep(sleep_for)


def _run_bounded(cmd, cwd, env, timeout=60, max_bytes=PROOF_OUTPUT, ro_binds=(), rw_bind=None):
    """Run cmd under non-optional OS confinement (bwrap or immutable local-only Docker) + rlimits + bounded stdout/stderr."""
    with tempfile.TemporaryDirectory(prefix="licences-dcfg-") as dcfg_dir:
        full_cmd, spawn_env, docker_cleanup = _os_confinement_cmd(
            cmd, cwd, env, ro_binds=ro_binds, rw_bind=rw_bind, dcfg_dir=dcfg_dir,
        )
        deadline = time.perf_counter() + timeout
        proc = subprocess.Popen(
            full_cmd, cwd=cwd, env=spawn_env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=lambda: _child_rlimits(timeout), close_fds=True,
        )
        sel = None
        bufs = {"out": bytearray(), "err": bytearray()}
        orig_exc = None
        try:
            sel = selectors.DefaultSelector()
            sel.register(proc.stdout, selectors.EVENT_READ, "out")
            sel.register(proc.stderr, selectors.EVENT_READ, "err")
            while sel.get_map():
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                for key, _ in sel.select(timeout=min(remaining, 0.5)):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        sel.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    bufs[key.data].extend(chunk)
                    if len(bufs[key.data]) > max_bytes:
                        return None, bytes(bufs["out"]), bytes(bufs["err"]), True
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(cmd, timeout)
            proc.wait(timeout=remaining)
            if time.perf_counter() > deadline:
                raise subprocess.TimeoutExpired(cmd, timeout)
            return proc.returncode, bytes(bufs["out"]), bytes(bufs["err"]), False
        except BaseException as exc:
            orig_exc = exc
            raise
        finally:
            cleanup_errors = []
            if sel is not None:
                try:
                    sel.close()
                except Exception as err:
                    cleanup_errors.append(f"selector close: {err}")
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception as err:
                        cleanup_errors.append(f"stream close: {err}")
            try:
                _kill_group(proc)
            except Exception as err:
                cleanup_errors.append(f"host group reap: {err}")
            try:
                _reap_container(docker_cleanup)
            except Exception as err:
                cleanup_errors.append(f"daemon container reap: {err}")
            if cleanup_errors:
                detail = "; ".join(cleanup_errors)
                if orig_exc is not None:
                    raise RuntimeError(f"cleanup failed ({detail}) after {type(orig_exc).__name__}: {orig_exc}") from orig_exc
                raise RuntimeError(f"cleanup failed: {detail}")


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


def _resolve_lock_dep_spec(spec, lock_pkg_by_key, lock_by_name):
    """Resolve a Cargo.lock dependencies entry ('name', 'name version', or 'name version (source)') to exact (name, ver, src)."""
    if not isinstance(spec, str) or not spec.strip():
        return None
    parts = spec.split()
    dname = parts[0]
    dver = parts[1] if len(parts) >= 2 else None
    dsrc = None
    if len(parts) >= 3 and parts[2].startswith("(") and parts[-1].endswith(")"):
        dsrc = " ".join(parts[2:])[1:-1]
    candidates = [k for k in lock_by_name.get(dname, ()) if (dver is None or k[1] == dver) and (dsrc is None or k[2] == dsrc)]
    if len(candidates) == 1:
        return candidates[0]
    return None


_SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_REQ_CLAUSE_RE = re.compile(r"^(>=|<=|>|<|=|\^|~)?\s*([0-9]+|\*)(?:\.([0-9]+|\*)(?:\.([0-9]+|\*))?)?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def _numeric_component(text, *, prerelease=False):
    """Return int for a Cargo numeric identifier, or None if leading-zero/overflow/non-numeric.

    Major/minor/patch identifiers are limited to u64. Numeric prerelease identifiers may exceed u64
    (pinned cargo 1.85.1 accepts them) but still reject leading zeros.
    """
    if not isinstance(text, str) or not text or any(ch not in "0123456789" for ch in text):
        return None
    if len(text) > 1 and text.startswith("0"):
        return None
    if not prerelease:
        # u64::MAX has 20 digits; reject longer tokens before integer conversion.
        if len(text) > 20:
            return None
        value = int(text)
        if value > 18446744073709551615:
            return None
        return value
    # Numeric prerelease identifiers are not limited to u64. Keep them as decimal
    # strings so arbitrarily long tokens do not hit Python's int conversion limit.
    return (len(text), text)


def _parse_pre(pre_str):
    """Parse SemVer §11 dot-separated prerelease identifiers into comparable tuples."""
    if pre_str is None:
        return None
    parts = pre_str.split(".")
    if not parts or any(not p for p in parts):
        return None
    out = []
    for p in parts:
        if p and all(ch in "0123456789" for ch in p):
            value = _numeric_component(p, prerelease=True)
            if value is None:
                return None
            out.append((0, value[0], value[1]))
        else:
            if not all(ch.isalnum() or ch == "-" for ch in p):
                return None
            out.append((1, 0, p))
    return tuple(out)


def _cmp_semver(v1, pre1, v2, pre2):
    """Compare two SemVer 2.0 versions per SemVer §11 (-1, 0, +1)."""
    if v1 != v2:
        return -1 if v1 < v2 else 1
    if pre1 is None and pre2 is None:
        return 0
    if pre1 is None:
        return 1
    if pre2 is None:
        return -1
    if pre1 == pre2:
        return 0
    return -1 if pre1 < pre2 else 1


def _parse_semver(ver):
    """Parse X.Y.Z[-pre][+build] -> ((major, minor, patch), parsed_pre_or_None) or None."""
    if not isinstance(ver, str):
        return None
    m = _SEMVER_RE.fullmatch(ver.strip())
    if not m:
        return None
    nums = [_numeric_component(m.group(i)) for i in (1, 2, 3)]
    if any(n is None for n in nums):
        return None
    pre = _parse_pre(m.group(4)) if m.group(4) is not None else None
    if m.group(4) is not None and pre is None:
        return None
    return (nums[0], nums[1], nums[2]), pre


def _normalize_wildcard_spelling(clause):
    """Map Cargo's x/X wildcard spellings onto '*', without touching prerelease text."""
    c = clause.strip()
    if c in ("x", "X"):
        return "*"
    # Only rewrite an x/X that occupies a version-component position, before any prerelease.
    head, sep, tail = c.partition("-")
    parts = head.split(".")
    changed = False
    for i, part in enumerate(parts):
        core = part.lstrip()
        op = ""
        body = core
        for prefix in (">=", "<=", ">", "<", "=", "^", "~"):
            if body.startswith(prefix):
                op = prefix
                body = body[len(prefix):].lstrip()
                break
        if body in ("x", "X"):
            parts[i] = part[: len(part) - len(part.lstrip())] + op + "*"
            changed = True
    if not changed:
        return c
    return ".".join(parts) + sep + tail


def _parse_semver_clause(clause):
    """Parse one Cargo SemVer requirement clause; return tuple or None if syntax is invalid."""
    c = _normalize_wildcard_spelling(clause)
    if not c:
        return None
    if c == "*":
        return ("*", 0, 0, 0, False, False, False, False, None)
    m = _REQ_CLAUSE_RE.fullmatch(c)
    if not m:
        return None
    op, s_maj, s_min, s_pat, raw_req_pre = m.groups()
    req_pre = _parse_pre(raw_req_pre) if raw_req_pre is not None else None
    if raw_req_pre is not None and req_pre is None:
        return None
    if s_maj == "*":
        # Bare '*' is valid only with no operator. '^*', '~*', '=*' are invalid in cargo 1.85.1.
        if op is not None or s_min is not None or s_pat is not None or raw_req_pre is not None:
            return None
        return ("*", 0, 0, 0, False, False, False, False, None)
    maj = _numeric_component(s_maj)
    if maj is None:
        return None
    is_min_wild = s_min == "*"
    is_pat_wild = s_pat == "*"
    if is_min_wild and (s_pat is not None or raw_req_pre is not None):
        return None
    if is_pat_wild and raw_req_pre is not None:
        return None
    has_min = s_min is not None and not is_min_wild
    has_pat = s_pat is not None and not is_pat_wild
    if raw_req_pre is not None and not (has_min and has_pat):
        return None
    mn = 0
    pt = 0
    if has_min:
        mn = _numeric_component(s_min)
        if mn is None:
            return None
    if has_pat:
        pt = _numeric_component(s_pat)
        if pt is None:
            return None
    # Comparison operators treat a trailing wildcard as the equivalent partial version:
    # >=1.* == >=1, >1.2.* == >1.2, <=1.* == <=1, <1.2.* == <1.2.
    if op in (">", ">=", "<", "<=") and is_min_wild:
        is_min_wild = False
        has_min = False
    if op in (">", ">=", "<", "<=") and is_pat_wild:
        is_pat_wild = False
        has_pat = False
    return (op, maj, mn, pt, is_min_wild, is_pat_wild, has_min, has_pat, req_pre)


def _semver_clause_matches(ver_tuple, pre, parsed_clause):
    """Evaluate one parsed Cargo SemVer comparator (prerelease opt-in is enforced whole-requirement in _semver_matches)."""
    op, maj, mn, pt, is_min_wild, is_pat_wild, has_min, has_pat, req_pre = parsed_clause
    if op == "*":
        return True
    req_v = (maj, mn, pt)
    if is_min_wild:
        return ver_tuple[0] == maj
    if is_pat_wild:
        return ver_tuple[:2] == (maj, mn)
    if op == "=":
        if not has_min:
            return ver_tuple[0] == maj
        if not has_pat:
            return ver_tuple[:2] == (maj, mn)
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) == 0
    if op == ">=":
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) >= 0
    if op == ">":
        if not has_min:
            return ver_tuple[0] > maj
        if not has_pat:
            return ver_tuple[:2] > (maj, mn)
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) > 0
    if op == "<=":
        if not has_min:
            return ver_tuple[0] <= maj
        if not has_pat:
            return ver_tuple[:2] <= (maj, mn)
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) <= 0
    if op == "<":
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) < 0
    if op == "~":
        if not has_min:
            return ver_tuple[0] == maj
        return _cmp_semver(ver_tuple, pre, req_v, req_pre) >= 0 and ver_tuple < (maj, mn + 1, 0)
    if not has_min:
        return ver_tuple[0] == maj
    if not has_pat:
        if maj > 0:
            return ver_tuple >= (maj, mn, 0) and ver_tuple < (maj + 1, 0, 0)
        return ver_tuple >= (0, mn, 0) and ver_tuple < (0, mn + 1, 0)
    if maj > 0:
        upper = (maj + 1, 0, 0)
    elif mn > 0:
        upper = (0, mn + 1, 0)
    else:
        upper = (0, 0, pt + 1)
    return _cmp_semver(ver_tuple, pre, req_v, req_pre) >= 0 and ver_tuple < upper


def _semver_matches(version_str, req_str):
    """Return True iff version_str satisfies Cargo SemVer requirement req_str (comma-separated AND clauses).

    Matches Cargo's semver::VersionReq::matches: all clauses must parse and hold, AND if version_str has
    a prerelease tag, at least one comparator in req_str must carry a prerelease tag on the exact same
    (major, minor, patch) tuple (never permitting unrelated prereleases on neighboring patches/minors).
    """
    parsed = _parse_semver(version_str)
    if parsed is None or not isinstance(req_str, str) or not req_str.strip():
        return False
    ver_tuple, pre = parsed
    raw_clauses = [part.strip() for part in req_str.split(",")]
    if not raw_clauses or any(not c for c in raw_clauses):
        return False
    parsed_clauses = []
    for c in raw_clauses:
        pc = _parse_semver_clause(c)
        if pc is None:
            return False
        parsed_clauses.append(pc)
    if len(parsed_clauses) > 1 and any(pc[0] == "*" for pc in parsed_clauses):
        return False
    if not all(_semver_clause_matches(ver_tuple, pre, pc) for pc in parsed_clauses):
        return False
    if pre is not None:
        return any(
            pc[8] is not None and pc[6] and pc[7] and (pc[1], pc[2], pc[3]) == ver_tuple
            for pc in parsed_clauses
        )
    return True


def _cond_spec_matches_target(dep_name, dep_source, dep_registry, dep_req, target_key):
    """Check whether a parent's manifest conditional dep matches a Cargo.lock target by exact name, registry/source, and SemVer req."""
    tname, tver, tsource = target_key
    if tname != dep_name:
        return False
    if tsource is None:
        return False  # local/workspace packages can NEVER be excused as conditional
    if dep_source is not None:
        if tsource != dep_source:
            return False
    elif dep_registry is not None:
        if tsource != dep_registry and tsource != f"registry+{dep_registry}":
            return False
    else:
        if tsource not in CRATES:
            return False
    if not _semver_matches(tver, dep_req):
        return False
    return True


def _parse_metadata(out_bytes, lock, lock_doc):
    """Validate and reconcile cargo metadata JSON against Cargo.lock by exact (name, version, source), version reqs, and parent-scoped conditionals."""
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
    seen_identities = set()
    parent_conditionals = {}
    for one in pkgs:
        if not isinstance(one, dict) or not isinstance(one.get("id"), str) or not isinstance(one.get("name"), str):
            return None, "the frozen Cargo resolution gave malformed package records"
        if one["id"] in pkg_by_id:
            return None, "the frozen Cargo resolution gave duplicate package IDs"
        pkey = (one["name"], str(one["version"]), one.get("source"))
        if pkey in seen_identities:
            return None, f"the frozen Cargo resolution gave duplicate resolved package identity {pkey[0]} {pkey[1]}"
        seen_identities.add(pkey)
        pkg_by_id[one["id"]] = pkey
        conds = []
        for dep in one.get("dependencies") or ():
            if isinstance(dep, dict) and isinstance(dep.get("name"), str):
                if dep.get("path"):
                    continue  # path/local dependencies are not registry sources and cannot excuse a registry package
                if dep.get("target") is not None or dep.get("optional") is True:
                    conds.append((dep["name"], dep.get("source"), dep.get("registry"), dep.get("req")))
        parent_conditionals[pkey] = conds
    node_by_id = {}
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not isinstance(node.get("dependencies"), list):
            return None, "the frozen Cargo resolution gave malformed resolve nodes"
        if node["id"] in node_by_id or node["id"] not in pkg_by_id:
            return None, "the frozen Cargo resolution resolve nodes do not match package IDs"
        node_by_id[node["id"]] = node["dependencies"]
    if set(node_by_id) != set(pkg_by_id):
        return None, "the frozen Cargo resolution package set does not match its resolve node set"
    if not all(isinstance(mid, str) and mid in node_by_id for mid in ws_members):
        return None, "the frozen Cargo resolution workspace members are missing from resolve nodes"
    # Build exact Cargo.lock graph keyed by (name, version, source)
    lock_pkgs = lock_doc.get("package", []) if isinstance(lock_doc, dict) else []
    lock_pkg_by_key = {}
    lock_by_name = {}
    for lp in lock_pkgs:
        if not isinstance(lp, dict) or not isinstance(lp.get("name"), str) or "version" not in lp:
            return None, f"{lock} has a malformed package entry"
        key = (lp["name"], str(lp["version"]), lp.get("source"))
        if key in lock_pkg_by_key:
            return None, f"{lock} has duplicate package entry {lp['name']} {lp['version']}"
        lock_pkg_by_key[key] = lp
        lock_by_name.setdefault(lp["name"], []).append(key)
    lock_edges = {}
    for key, lp in lock_pkg_by_key.items():
        targets = set()
        for spec in lp.get("dependencies", ()) or ():
            tkey = _resolve_lock_dep_spec(spec, lock_pkg_by_key, lock_by_name)
            if tkey is None:
                return None, f"{lock} has unresolved or ambiguous dependency {spec!r} on {key[0]} {key[1]}"
            targets.add(tkey)
        lock_edges[key] = targets
    # Reconcile every resolved edge against Cargo.lock exact (name, version, source) edges
    for nid, dep_ids in node_by_id.items():
        pkey = pkg_by_id[nid]
        if pkey not in lock_pkg_by_key:
            return None, f"resolved package {pkey[0]} {pkey[1]} is missing from {lock}"
        allowed_targets = lock_edges[pkey]
        for did in dep_ids:
            if not isinstance(did, str) or did not in pkg_by_id:
                return None, "the frozen Cargo resolution has a dangling dependency edge"
            dkey = pkg_by_id[did]
            if dkey not in allowed_targets:
                return None, f"resolved edge {pkey[0]} {pkey[1]} -> {dkey[0]} {dkey[1]} is missing from {lock}"
    resolved = set(pkg_by_id.values())
    missing = set(lock_pkg_by_key) - resolved
    if missing:
        # Missing local/workspace packages (source is None) are NEVER excused as conditional
        missing_local = sorted([k for k in missing if k[2] is None], key=str)
        if missing_local:
            names = ", ".join(f"{name} {version}" for name, version, _ in missing_local[:5])
            return None, f"{lock} has missing local package {names} not resolved by cargo"
        # Parent-scoped + exact registry/source + Cargo SemVer version constraint reconciliation
        explained = set()
        stack = []
        for pkey in resolved:
            pconds = parent_conditionals.get(pkey, ())
            if not pconds:
                continue
            for tkey in lock_edges.get(pkey, ()):
                if tkey in missing and tkey not in explained:
                    if any(_cond_spec_matches_target(dn, ds, dr, dq, tkey) for dn, ds, dr, dq in pconds):
                        explained.add(tkey)
                        stack.append(tkey)
        while stack:
            cur = stack.pop()
            for tkey in lock_edges.get(cur, ()):
                if tkey in missing and tkey not in explained:
                    explained.add(tkey)
                    stack.append(tkey)
        unaccounted = sorted(missing - explained, key=str)
        if unaccounted:
            names = ", ".join(f"{name} {version}" for name, version, _ in unaccounted[:5])
            return None, f"{lock} has unreferenced package {names} not resolved by cargo"
    return resolved, None


def read_bounded_file(path, limit):
    """Read a regular non-symlink file with strict pre-allocation lstat size check and bounded streaming read."""
    try:
        st = os.lstat(path)
    except OSError as error:
        return None, f"cannot stat {path.name} ({type(error).__name__})"
    if not stat.S_ISREG(st.st_mode):
        return None, f"{path.name} is not a regular file"
    if st.st_size > limit:
        return None, f"{path.name} exceeds compressed size bound ({st.st_size} > {limit} bytes)"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as error:
        return None, f"cannot open {path.name} ({type(error).__name__})"
    buf = bytearray()
    try:
        with os.fdopen(fd, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                if len(buf) + len(chunk) > limit:
                    return None, f"{path.name} exceeds compressed size bound ({limit} bytes)"
                buf.extend(chunk)
    except OSError as error:
        return None, f"cannot read {path.name} ({type(error).__name__})"
    return bytes(buf), None


def verify_crate_archive(archive_source, expected_sha256, expected_name, expected_version, *, remaining_budget=MAX_TOTAL_EXTRACTED):
    """Verify a .crate gzipped tar archive's exact SHA-256 and extract regular files with strict pre-allocation bounds.

    Accepts either a Path (read with pre-allocation lstat + bounded streaming read) or bytes.
    Enforces compressed-size bound, exact SHA-256 before decompression, entry-count bound,
    per-crate AND aggregate expanded-byte decompression-bomb guards, duplicate-member rejection,
    link rejection, and path-traversal rejection. Returns (files_dict, error).
    """
    if isinstance(archive_source, Path):
        archive_bytes, rerr = read_bounded_file(archive_source, MAX_CRATE_COMPRESSED)
        if rerr is not None:
            return None, f"crate archive for {expected_name} {expected_version}: {rerr}"
    else:
        archive_bytes = archive_source
        if len(archive_bytes) > MAX_CRATE_COMPRESSED:
            return None, f"crate archive for {expected_name} {expected_version} exceeds compressed size bound"
    actual_sha = hashlib.sha256(archive_bytes).hexdigest()
    if actual_sha != expected_sha256:
        return None, f"crate archive SHA-256 mismatch for {expected_name} {expected_version}"
    per_crate_budget = min(MAX_CRATE_EXPANDED, max(0, remaining_budget))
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
                remaining = per_crate_budget - total_expanded
                if member.size < 0 or member.size > remaining:
                    return None, f"crate archive for {expected_name} {expected_version} exceeds expanded size bound"
                fobj = tf.extractfile(member)
                if fobj is None:
                    return None, f"cannot read crate archive entry {rel!r}"
                chunks = bytearray()
                while True:
                    chunk = fobj.read(min(65536, remaining - len(chunks) + 1))
                    if not chunk:
                        break
                    chunks.extend(chunk)
                    if len(chunks) > remaining:
                        return None, f"crate archive for {expected_name} {expected_version} exceeds expanded size bound"
                total_expanded += len(chunks)
                extracted[rel] = bytes(chunks)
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
        # Preserve downstream manifest/lockfile refusal precision before external archive cache lookup:
        try:
            root_doc = tomllib.loads((run_at / CARGO).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return None, "the frozen locked Cargo resolution failed (manifest parse failed)"
        if not isinstance(root_doc, dict) or ("package" not in root_doc and "workspace" not in root_doc):
            return None, "the frozen locked Cargo resolution failed (manifest parse failed)"
        if isinstance(lock_doc, dict) and isinstance(lock_doc.get("package"), list):
            by_name_count = Counter(p.get("name") for p in lock_doc["package"] if isinstance(p, dict) and isinstance(p.get("name"), str))
            for lp in lock_doc["package"]:
                if isinstance(lp, dict):
                    for spec in lp.get("dependencies", ()) or ():
                        if isinstance(spec, str) and len(spec.split()) == 1 and by_name_count.get(spec, 0) > 1:
                            return None, "the frozen locked Cargo resolution failed (lockfile rejected)"
        # Map local verified_vendors by (name, version, source) so archive provenance can validate & govern them.
        local_vendors = {}
        for vfolder, vname, vver, vsource, vfiles in (verified_vendors or ()):
            local_vendors[(vname, vver, vsource)] = (vfolder, vfiles)
        sources_dirs = {}
        vendor_root = Path(tmp) / "verified-vendor"
        remaining_budget = MAX_TOTAL_EXTRACTED
        all_external = [
            one for one in (lock_doc.get("package", []) if isinstance(lock_doc, dict) else ())
            if isinstance(one, dict) and isinstance(one.get("source"), str)
        ]
        for one in all_external:
            if not one["source"].startswith(("registry+", "sparse+")):
                return None, f"unsupported external source {one['source']!r} for {one.get('name')} {one.get('version')} has no verified offline provenance; refused before running cargo"
        external_pkgs = all_external
        if external_pkgs:
            cache_env = os.environ.get("LICENCES_CARGO_CACHE")
            if not cache_env:
                first = external_pkgs[0]
                return None, f"missing verified crate archive cache for external package {first.get('name')} {first.get('version')} (local vendor alone is not trusted without a verified .crate archive)"
            cache_dir = Path(cache_env)
            if not cache_dir.is_dir():
                return None, "LICENCES_CARGO_CACHE is not a readable directory"
            for one in external_pkgs:
                cname, cver, csum, vsource = one.get("name"), str(one.get("version")), one.get("checksum"), one["source"]
                if not isinstance(cname, str) or not isinstance(csum, str) or not HEX64.fullmatch(csum):
                    return None, f"cannot verify crate archive for {cname} {cver}: missing checksum in {lock}"
                src_tag = hashlib.sha256(vsource.encode()).hexdigest()[:12]
                # Exact archive lookup: source-tagged archive first (supports multi-registry disambiguation), then standard crates.io name
                candidates = [cache_dir / f"{cname}-{cver}-{src_tag}.crate"]
                if vsource in CRATES:
                    candidates.append(cache_dir / f"{cname}-{cver}.crate")
                archive_path = next((p for p in candidates if p.exists() or p.is_symlink()), None)
                if archive_path is None:
                    return None, f"missing verified crate archive for {cname} {cver} ({vsource}); local vendor alone is not trusted without a verified .crate archive"
                extracted, aerr = verify_crate_archive(archive_path, csum, cname, cver, remaining_budget=remaining_budget)
                if aerr is not None:
                    return None, aerr
                remaining_budget -= sum(len(b) for b in extracted.values())
                # If a local vendor copy also exists, EVERY path & byte must match the verified archive
                lkey = (cname, cver, vsource)
                if lkey in local_vendors:
                    lv_folder, lv_files = local_vendors[lkey]
                    if set(lv_files) != set(extracted) or any(lv_files[k] != extracted[k] for k in extracted):
                        return None, f"local vendor {lv_folder} for {cname} {cver} differs from verified crate archive"
                vendor_root.mkdir(exist_ok=True)
                src_dir = vendor_root / f"src-{src_tag}"
                src_dir.mkdir(exist_ok=True)
                vdest = src_dir / f"{cname}-{cver}-{src_tag}"
                if vdest.exists():
                    return None, f"duplicate vendored destination for {cname} {cver} ({vsource})"
                vdest.mkdir()
                files_hashes = {}
                for rel, raw_bytes in extracted.items():
                    out_f = vdest / rel
                    out_f.parent.mkdir(parents=True, exist_ok=True)
                    out_f.write_bytes(raw_bytes)
                    files_hashes[rel] = hashlib.sha256(raw_bytes).hexdigest()
                (vdest / ".cargo-checksum.json").write_text(json.dumps({"package": csum, "files": files_hashes}))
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
            toolchain_root = str(Path(tool).resolve().parent.parent)
            rustc_root = str(Path(rustc_tool).resolve().parent.parent)
            rc, out_bytes, err_bytes, exceeded = _run_bounded(
                [tool, "metadata", "--locked", "--offline", "--format-version", "1"],
                cwd=run_at, env=env, timeout=60, max_bytes=PROOF_OUTPUT,
                ro_binds=(toolchain_root, rustc_root), rw_bind=tmp,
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
