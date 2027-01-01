#!/usr/bin/env python3
"""Provision and verify the pre-published official Rust 1.85.1 toolchain with strict bounds,
and verify non-optional OS confinement (bubblewrap) without relaxing host kernel security policy.

Upstream provenance (https://static.rust-lang.org/dist/):
  - channel-rust-1.85.1.toml
  - cargo-1.85.1-x86_64-unknown-linux-gnu.tar.xz.sha256
  - rustc-1.85.1-x86_64-unknown-linux-gnu.tar.xz.sha256
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

ARTIFACTS = [
    (
        "https://static.rust-lang.org/dist/cargo-1.85.1-x86_64-unknown-linux-gnu.tar.xz",
        "7373132c13e394755d15f01bda4374af59b4daef01b12a83cb3df3f3be38e289",
        "cargo-1.85.1-x86_64-unknown-linux-gnu/cargo/",
    ),
    (
        "https://static.rust-lang.org/dist/rustc-1.85.1-x86_64-unknown-linux-gnu.tar.xz",
        "92a5c532b9e87912190128704e0d65825912e3b08a6ee9203c4068d6d1df62c4",
        "rustc-1.85.1-x86_64-unknown-linux-gnu/rustc/",
    ),
]
EXPECTED_CARGO_SHA = "87e9ff02f95ea17d877e7c4eeb0f365f50fe3827f5afec132131ff3b8031a57e"
EXPECTED_RUSTC_SHA = "f8d033fd72e878ec60493788c8bffec2e6c154dcab6f0cb4c145af8ada26a7ed"
MAX_TARBALL_BYTES = 160 * 1024 * 1024
MAX_MEMBERS = 8192
MAX_EXPANDED_BYTES = 600 * 1024 * 1024
CHUNK = 65536


def safe_rel(rel: str) -> bool:
    p = PurePosixPath(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts


def verify_bwrap() -> None:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise SystemExit("OS confinement unavailable: bwrap (bubblewrap) is not installed")
    cmd = [
        bwrap,
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
        "--ro-bind-try", "/lib64", "/lib64",
        "--ro-bind", "/bin", "/bin",
        "--ro-bind", "/etc", "/etc",
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
        "--die-with-parent",
        "--",
        sys.executable, "-c",
        "import os, socket; print('bwrap-netns:', socket.if_nameindex(), 'pid:', os.getpid())",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    if res.returncode != 0:
        raise SystemExit(f"OS confinement probe failed (no kernel policy relaxation allowed): {res.stderr.strip()}")
    print(res.stdout.strip())


def main() -> None:
    verify_bwrap()
    root = Path(os.environ.get("LICENCES_TOOLCHAIN_ROOT", "/home/runner/licences-rust-1.85.1")).resolve()
    cargo = root / "bin/cargo"
    rustc = root / "bin/rustc"
    if cargo.is_file() and rustc.is_file():
        with open(cargo, "rb") as f:
            c_sha = hashlib.file_digest(f, "sha256").hexdigest()
        with open(rustc, "rb") as f:
            r_sha = hashlib.file_digest(f, "sha256").hexdigest()
        if c_sha == EXPECTED_CARGO_SHA and r_sha == EXPECTED_RUSTC_SHA:
            if env_file := os.environ.get("GITHUB_ENV"):
                with open(env_file, "a") as f:
                    f.write(f"LICENCES_CARGO_BIN={cargo}\n")
                    f.write(f"LICENCES_RUSTC_BIN={rustc}\n")
            print("Reused verified pre-published Rust 1.85.1 toolchain:", cargo, rustc)
            return

    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o755)
    dl_dir = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "rust-dl"
    dl_dir.mkdir(parents=True, exist_ok=True)

    total_expanded = 0
    for url, expected_tar_sha, prefix in ARTIFACTS:
        tar_path = dl_dir / Path(url).name
        hasher = hashlib.sha256()
        downloaded = 0
        with urllib.request.urlopen(url, timeout=60) as resp, open(tar_path, "wb") as out:
            while True:
                buf = resp.read(CHUNK)
                if not buf:
                    break
                downloaded += len(buf)
                if downloaded > MAX_TARBALL_BYTES:
                    raise SystemExit(f"Tarball exceeds size bound ({MAX_TARBALL_BYTES} B): {url}")
                hasher.update(buf)
                out.write(buf)
        actual_tar_sha = hasher.hexdigest()
        if actual_tar_sha != expected_tar_sha:
            raise SystemExit(f"Tarball SHA-256 mismatch for {url}: {actual_tar_sha} != {expected_tar_sha}")
        members_seen = 0
        with tarfile.open(tar_path, "r:xz") as tf:
            for m in tf:
                members_seen += 1
                if members_seen > MAX_MEMBERS:
                    raise SystemExit(f"Tarball exceeds member bound ({MAX_MEMBERS}): {url}")
                if not m.name.startswith(prefix):
                    continue
                rel = m.name[len(prefix):]
                if not rel or not (rel.startswith("bin/cargo") or rel.startswith("bin/rustc") or rel.startswith("lib/")):
                    continue
                if not safe_rel(rel):
                    raise SystemExit(f"Unsafe tarball member path: {m.name!r}")
                dest = root / rel
                if m.isdir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    if m.size < 0 or total_expanded + m.size > MAX_EXPANDED_BYTES:
                        raise SystemExit(f"Expanded size exceeds bound ({MAX_EXPANDED_BYTES} B)")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with tf.extractfile(m) as src, open(dest, "wb") as dst:
                        while True:
                            buf = src.read(CHUNK)
                            if not buf:
                                break
                            total_expanded += len(buf)
                            if total_expanded > MAX_EXPANDED_BYTES:
                                raise SystemExit(f"Expanded size exceeds bound ({MAX_EXPANDED_BYTES} B)")
                            dst.write(buf)
                    os.chmod(dest, m.mode & ~0o022)
                elif m.issym():
                    if m.linkname.startswith("/"):
                        raise SystemExit(f"Absolute symlink rejected: {m.name} -> {m.linkname}")
                    resolved = (dest.parent / m.linkname).resolve()
                    if root not in resolved.parents and resolved != root:
                        raise SystemExit(f"Escaping symlink rejected: {m.name} -> {m.linkname}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if dest.exists() or dest.is_symlink():
                        dest.unlink()
                    os.symlink(m.linkname, dest)
                else:
                    raise SystemExit(f"Disallowed tarball member type: {m.name!r}")
        tar_path.unlink()

    with open(cargo, "rb") as f:
        c_sha = hashlib.file_digest(f, "sha256").hexdigest()
    with open(rustc, "rb") as f:
        r_sha = hashlib.file_digest(f, "sha256").hexdigest()
    if c_sha != EXPECTED_CARGO_SHA:
        raise SystemExit(f"Extracted cargo binary SHA-256 mismatch: {c_sha}")
    if r_sha != EXPECTED_RUSTC_SHA:
        raise SystemExit(f"Extracted rustc binary SHA-256 mismatch: {r_sha}")
    if env_file := os.environ.get("GITHUB_ENV"):
        with open(env_file, "a") as f:
            f.write(f"LICENCES_CARGO_BIN={cargo}\n")
            f.write(f"LICENCES_RUSTC_BIN={rustc}\n")
    print("Verified pre-published Rust 1.85.1 toolchain:", cargo, rustc, f"expanded={total_expanded}B")


if __name__ == "__main__":
    main()
