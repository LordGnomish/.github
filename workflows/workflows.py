#!/usr/bin/env python3
"""Looks at the workflows of a repository, and is red if one of them is not right.

It only reads. It says how many files it looked at, which version of each tool, and which entries of the list were used.

In GitHub it needs no arguments: HEAD is the merge of the pull request into the newest base, and BASE its first parent.
On this computer: workflows.py [BASE] [HEAD]. Without BASE it looks only at the files that lie here.

YAML is read with yq, never with a reader of our own. actionlint and zizmor run over every workflow. A finding is red.
What the base already had can be excused in .github/workflow-exceptions.toml, with a reason and a last day at most 60 days away.
Only the list in BASE counts. A required job stands in .github/required-jobs.toml of the repository that is checked.

A lock in .github/workflows/actions.lock is verified when it is there. Without a lock, every uses must be a full commit,
and the actions that those actions call are looked at as well.
"""

import datetime
import functools
import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINNED = re.compile(r"[A-Za-z0-9][\w.-]*(/[\w.-]+)+@[0-9a-f]{40}", re.ASCII)
WRITE = re.compile(r"(?:^|\s)(?:[\w-]+:\s*write|write-all)\b")
HOSTED = re.compile(r"^(ubuntu|windows|macos)-")
TOOLS = {
    "actionlint": ("1.7.12", True, {
        ("Linux", "x86_64"): ("https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz", "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8", "actionlint"),
        ("Linux", "aarch64"): ("https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_arm64.tar.gz", "325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6", "actionlint"),
    }),
    "zizmor": ("1.33.1", True, {
        ("Linux", "x86_64"): ("https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-x86_64-unknown-linux-gnu.tar.gz", "3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43", "zizmor"),
        ("Linux", "aarch64"): ("https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-aarch64-unknown-linux-gnu.tar.gz", "aa487c792a7cbbe86e4f8dccd3b66de33b3b51813c090aaa0842d7ea08a3fc35", "zizmor"),
    }),
    "yq": ("4.55.1", False, {
        ("Linux", "x86_64"): ("https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64", "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9", ""),
        ("Linux", "aarch64"): ("https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_arm64", "69d0349df0e6b6bcedc7261d4672c09169505fbbbce277e4a20dcec8ee7580e9", ""),
    }),
    "actions-lock": ("0.5.1", False, {
        ("Linux", "x86_64"): ("https://github.com/github/gh-actions-lock/releases/download/v0.5.1/linux-amd64", "94009f287cfcc046ff371824824c203a8a44c981ca2dac344052744897c29c3a", ""),
        ("Linux", "aarch64"): ("https://github.com/github/gh-actions-lock/releases/download/v0.5.1/linux-arm64", "b51f0ba96784950bf945272c7e0d3f9fb4c53d378b37070f8eb6cdbe71b190a8", ""),
    }),
}
CACHE = Path(tempfile.mkdtemp(prefix="workflows-tools-"))


class Bad(Exception):
    """Something that is red, in words."""


def git(*words, binary=False):
    done = subprocess.run(["git", *words], capture_output=True, check=False)
    if done.returncode:
        raise Bad(done.stderr.decode(errors="replace") or f"git {' '.join(words)}")
    return done.stdout if binary else done.stdout.decode(errors="surrogateescape")


def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


@functools.cache
def tool(name):
    """The program, fresh from its release. Another checksum does not start."""
    version, packed, archives = TOOLS[name]
    url, digest, inner = archives.get((platform.system(), platform.machine()), ("", "", ""))
    if not url:
        raise Bad(f"{name} has no checksum here for this machine")
    blob = fetch(url)
    if hashlib.sha256(blob).hexdigest() != digest:
        raise Bad(f"{name} does not have its checksum")
    path = CACHE / name
    if packed:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as files:
            path.write_bytes(files.extractfile(inner).read())
    else:
        path.write_bytes(blob)
    path.chmod(0o700)
    return path, version


def run(program, *words, cwd=None):
    return subprocess.run([program, *words], cwd=cwd, capture_output=True, text=True, check=False)


def load_yaml(path):
    done = run(tool("yq")[0], "-o=json", path)
    if done.returncode:
        raise Bad(f"{path} cannot be read")
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise Bad(f"{path} cannot be read") from error
    if not isinstance(data, dict):
        raise Bad(f"{path} cannot be read")
    return data


def workflow_files(root):
    folder = root / ".github" / "workflows"
    if not folder.is_dir():
        raise Bad("there is no workflow")
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    files = [path for path in files if path.name != "actions.lock"]
    if not files:
        raise Bad("there is no workflow")
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise Bad(f"{path.name} cannot be read")
    return files


def events_of(data):
    on = data.get("on", data.get(True))
    if isinstance(on, str):
        return {on: None}
    if isinstance(on, list):
        return {name: None for name in on if isinstance(name, str)}
    return on if isinstance(on, dict) else {}


def walk_uses(node):
    if isinstance(node, dict):
        if "uses" in node:
            yield node["uses"]
        for child in node.values():
            yield from walk_uses(child)
    elif isinstance(node, list):
        for child in node:
            yield from walk_uses(child)


def job_name(job_id, job):
    return job.get("name") if isinstance(job, dict) and isinstance(job.get("name"), str) else job_id


def permissions_of(data, job):
    if isinstance(job, dict) and "permissions" in job:
        return job["permissions"]
    return data.get("permissions")


def is_public():
    value = os.environ.get("GITHUB_REPOSITORY_VISIBILITY") or os.environ.get("WORKFLOWS_PUBLIC", "public")
    return value.lower() != "private"


def raw_write_without_why(text):
    for line in text.splitlines():
        body = line.split("#", 1)[0]
        if WRITE.search(body) and "#" not in line:
            return True
    return False


def labels_of(job):
    runs = job.get("runs-on")
    if isinstance(runs, str) and "matrix." in runs:
        key = runs.split("matrix.", 1)[1].split("}", 1)[0].strip()
        matrix = ((job.get("strategy") or {}).get("matrix") or {}).get(key)
        if isinstance(matrix, list):
            return matrix
    return runs


def hosted(runs_on):
    labels = runs_on if isinstance(runs_on, list) else [runs_on]
    return all(isinstance(label, str) and HOSTED.match(label) and "self-hosted" not in label for label in labels)


def findings_from_tools(files):
    found = []
    # zizmor in a git root also reads actions.lock, which is not a workflow
    copies, names = [], {}
    place = Path(tempfile.mkdtemp(prefix="workflows-yaml-"))
    for path in files:
        copy = place / Path(path).name
        copy.write_text(Path(path).read_text())
        copies.append(str(copy))
        names[copy.name] = str(path)
        names[str(copy)] = str(path)
    files = copies
    actionlint, _ = tool("actionlint")
    config = Path(".github/actionlint.yaml")
    options = ["-shellcheck=", "-pyflakes=", "-format", "{{json .}}"]
    if config.is_file():
        options = ["-config-file", str(config.resolve()), *options]
    done = run(actionlint, *options, *files)
    if done.returncode not in (0, 1) or (done.returncode and not done.stdout.strip()):
        raise Bad("a workflow cannot be read")
    try:
        errors = json.loads(done.stdout or "[]")
    except json.JSONDecodeError as error:
        raise Bad("a workflow cannot be read") from error
    if not isinstance(errors, list):
        raise Bad("a workflow cannot be read")
    for error in errors:
        if error.get("kind") == "syntax-check":
            raise Bad("a workflow cannot be read")
        found.append(("actionlint", names.get(Path(error.get("filepath", "")).name, error.get("filepath", "")), error.get("kind", ""), error.get("message", "")))
    zizmor, _ = tool("zizmor")
    done = run(zizmor, "--offline", "--strict-collection", "--format=json-v1", *files)
    if done.returncode in (1, 2, 3) or (done.returncode and not done.stdout.strip().startswith("[")):
        raise Bad("a workflow cannot be read")
    try:
        errors = json.loads(done.stdout or "[]")
    except json.JSONDecodeError as error:
        raise Bad("a workflow cannot be read") from error
    for error in errors:
        path = ""
        try:
            path = error["locations"][0]["symbolic"]["key"]["Local"]["verbatim_path"]
        except (KeyError, IndexError, TypeError):
            path = ""
        found.append(("zizmor", names.get(Path(path).name, path), error.get("ident", ""), error.get("desc", "")))
    return found


def local_action(root, uses):
    path = uses[2:] if uses.startswith("./") else uses[2:] if uses.startswith("$/") else ""
    if not path:
        return None
    for name in ("action.yml", "action.yaml"):
        candidate = root / path / name
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def remote_action(uses):
    spec, _, commit = uses.partition("@")
    parts = spec.split("/")
    if len(parts) < 2 or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Bad(f"an action without a full commit: {uses}")
    owner, repo, rest = parts[0], parts[1], "/".join(parts[2:])
    names = [f"{rest}/action.yml", f"{rest}/action.yaml"] if rest and not rest.endswith((".yml", ".yaml")) else [rest] if rest else ["action.yml", "action.yaml"]
    last = None
    for name in names:
        try:
            return fetch(f"https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{name}").decode()
        except OSError as error:
            last = error
    raise Bad(f"an action cannot be read: {uses}") from last


def check_uses(root, uses, seen):
    if not isinstance(uses, str) or uses in seen:
        return
    seen.add(uses)
    if uses.startswith(("./", "$/")):
        path = local_action(root, uses)
        if path is None:
            raise Bad(f"an action cannot be read: {uses}")
        data = load_yaml(path)
        for child in walk_uses(data):
            check_uses(root, child, seen)
        return
    if uses.startswith("docker://"):
        if "@sha256:" not in uses:
            raise Bad(f"an action without a full commit: {uses}")
        return
    if not PINNED.fullmatch(uses):
        raise Bad(f"an action without a full commit: {uses}")
    text = remote_action(uses)
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as handle:
        handle.write(text)
        path = Path(handle.name)
    try:
        data = load_yaml(path)
    finally:
        path.unlink(missing_ok=True)
    for child in walk_uses(data):
        check_uses(root, child, seen)


def check_lock(root):
    lock = root / ".github" / "workflows" / "actions.lock"
    if not lock.exists():
        return False
    if lock.is_symlink() or not lock.is_file():
        raise Bad("the lock cannot be read")
    program, _ = tool("actions-lock")
    done = run(program, "--verify", "--json", cwd=root)
    if done.returncode == 2 or not done.stdout.strip():
        raise Bad("the lock cannot be read")
    try:
        report = json.loads(done.stdout)
    except json.JSONDecodeError as error:
        raise Bad("the lock cannot be read") from error
    if not report.get("valid"):
        raise Bad("the lock does not fit, or a workflow stands outside of it")
    return True


def read_toml(commit, name):
    if commit:
        if not git("ls-tree", "--full-tree", commit, name):
            return {}
        text = git("cat-file", "blob", f"{commit}:{name}")
    else:
        path = Path(name)
        if not path.is_file():
            return {}
        text = path.read_text()
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Bad(f"{name} is not toml: {error}") from error


def exceptions(commit, today):
    data = read_toml(commit, ".github/workflow-exceptions.toml")
    entries = data.get("finding", [])
    if data and set(data) - {"finding"}:
        raise Bad("an exception has a name that nobody knows")
    if not isinstance(entries, list):
        raise Bad("the list of exceptions cannot be read")
    allowed = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "reason", "until"}:
            raise Bad("an exception needs id, reason and until")
        if not all(isinstance(entry[key], str) and entry[key].strip() for key in ("id", "reason", "until")):
            raise Bad("an exception needs a reason")
        try:
            last = datetime.date.fromisoformat(entry["until"])
        except ValueError as error:
            raise Bad("an exception has a last day that cannot be read") from error
        if last < today:
            raise Bad(f"an exception is expired: {entry['id']}")
        if last > today + datetime.timedelta(days=60):
            raise Bad(f"an exception is stale: {entry['id']}")
        allowed.append(entry["id"])
    return allowed


def required_jobs(commit):
    data = read_toml(commit or "", ".github/required-jobs.toml") if commit else (
        tomllib.loads(Path(".github/required-jobs.toml").read_text()) if Path(".github/required-jobs.toml").is_file() else {}
    )
    jobs = data.get("jobs", [])
    if data and (set(data) - {"jobs"} or not isinstance(jobs, list) or not all(isinstance(name, str) and name for name in jobs)):
        raise Bad("the list of required jobs cannot be read")
    return jobs


def skipped(data, job):
    events = events_of(data)
    pull = events.get("pull_request")
    if "pull_request" not in events:
        return True
    if isinstance(pull, dict) and ({"paths", "paths-ignore"} & pull.keys()):
        return True
    return isinstance(job, dict) and "if" in job


def shared_problems(base, head):
    if not base or not Path("checks.toml").is_file() or not Path("tests.py").is_file():
        return []
    found = []
    for name in ("tests.py", "test_tests.py"):
        try:
            old, new = git("rev-parse", f"{base}:{name}"), git("rev-parse", f"{head}:{name}")
        except Bad:
            found.append(f"{name} cannot be compared with the trusted base")
            continue
        if old != new:
            found.append(f"{name} changed")
    try:
        listed = tomllib.loads(git("cat-file", "blob", f"{base}:checks.toml")).get("checks") or {}
    except (Bad, tomllib.TOMLDecodeError):
        return [*found, "checks.toml of the trusted base cannot be read"]
    try:
        now = tomllib.loads(Path("checks.toml").read_text()).get("checks") or {}
    except (OSError, tomllib.TOMLDecodeError):
        return [*found, "checks.toml cannot be read"]
    for name in listed:
        if name not in now or not Path(name).is_dir():
            found.append(f"the check {name} is gone")
    return found


def look(base, head):
    today = datetime.date.today()
    files = workflow_files(Path("."))
    trees = {path: load_yaml(path) for path in files}
    problems = findings_from_tools([str(path) for path in files])
    names = {}
    public = is_public()
    locked = check_lock(Path("."))
    seen = set()
    jobs = {}
    for path, data in trees.items():
        text = path.read_text()
        if "permissions" not in data:
            problems.append(("workflows", str(path), "permissions", "a workflow without permissions"))
        if raw_write_without_why(text):
            problems.append(("workflows", str(path), "permissions", "may write without a word why"))
        if "pull_request_target" in events_of(data):
            problems.append(("workflows", str(path), "pull_request_target", "a workflow with pull_request_target"))
        for job_id, job in (data.get("jobs") or {}).items():
            if not isinstance(job, dict):
                raise Bad(f"{path} cannot be read")
            name = job_name(job_id, job)
            names.setdefault(name, []).append(str(path))
            jobs[name] = (data, job)
            if job.get("continue-on-error") is True:
                problems.append(("workflows", str(path), "continue-on-error", "continue-on-error on a job"))
            if public and "runs-on" in job and not hosted(labels_of(job)):
                problems.append(("workflows", str(path), "self-hosted", "a public repository on a machine of our own"))
        if not locked:
            for uses in walk_uses(data):
                check_uses(Path("."), uses, seen)
    for name, places in names.items():
        if len(places) > 1:
            problems.append(("workflows", ",".join(places), "same-name", f"two checks with the same name: {name}"))
    for name in required_jobs(base):
        if name not in jobs:
            problems.append(("workflows", "", "required", f"a required job is not there: {name}"))
        elif skipped(*jobs[name]):
            problems.append(("workflows", "", "required", f"a required job is skipped for some pull requests: {name}"))
    if Path(".github/workflow-exceptions.toml").is_file():
        exceptions("", today)  # a broken list in HEAD is red at once, because after it every other pull request would be
    allowed = exceptions(base, today) if base else exceptions("", today)
    ids = [f"{tool}:{path}:{kind}:{message}" for tool, path, kind, message in problems]
    used = [item for item in allowed if item in ids]
    rest = [item for item in ids if item not in allowed]
    extra = shared_problems(base, head)
    print(f"Looked at {len(files)} workflow files")
    print(f"actionlint {tool('actionlint')[1]}, zizmor {tool('zizmor')[1]}, yq {tool('yq')[1]}, actions-lock {tool('actions-lock')[1]}")
    print(f"Entries of the list that were used: {len(used)}")
    for item in used:
        print(f"used: {item}")
    for item in rest:
        print(item)
    for item in extra:
        print(item)
    return bool(rest or extra)


def arguments():
    merge = re.fullmatch(r"refs/pull/(\d+)/merge", os.environ.get("GITHUB_REF", ""))
    if len(sys.argv) >= 3:
        return sys.argv[1], sys.argv[2]
    if merge:
        return "HEAD^1", "HEAD"
    if len(sys.argv) == 2:
        return sys.argv[1], "HEAD"
    return "", "HEAD"


def main():
    try:
        base, head = arguments()
        if base:
            git("rev-parse", "--verify", base)
            git("rev-parse", "--verify", head)
        return look(base, head)
    except Bad as error:
        print(str(error), file=sys.stderr)
        return True


if __name__ == "__main__":
    sys.exit(main())
