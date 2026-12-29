#!/usr/bin/env python3
"""Looks at the workflows of a repository, and is red if one of them is not right. It only reads."""
import datetime, functools, hashlib, io, json, os, re, subprocess, sys, tarfile, tempfile, tomllib, urllib.request
from collections import Counter
from pathlib import Path
PINNED = re.compile(r"[A-Za-z0-9][\w.-]*(/[\w.-]+)+@[0-9a-f]{40}", re.ASCII)
WRITE = re.compile(r"(?:^|\s)(?:[\w-]+:\s*write|write-all)\b")
HOSTED = re.compile(r"^(ubuntu|windows|macos)-")
TOOLS = {
    "actionlint": ("1.7.12", True, "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz", "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8", "actionlint"),
    "zizmor": ("1.33.1", True, "https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-x86_64-unknown-linux-gnu.tar.gz", "3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43", "zizmor"),
    "yq": ("4.55.1", False, "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64", "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9", ""),
    "actions-lock": ("0.5.1", False, "https://github.com/github/gh-actions-lock/releases/download/v0.5.1/linux-amd64", "94009f287cfcc046ff371824824c203a8a44c981ca2dac344052744897c29c3a", ""),
}
CACHE = Path(tempfile.mkdtemp(prefix="workflows-tools-"))
class Bad(Exception):
    """Something that is red, in words."""
def git(*words):
    done = subprocess.run(["git", *words], capture_output=True, check=False)
    if done.returncode:
        raise Bad(done.stderr.decode(errors="replace") or "git")
    return done.stdout.decode(errors="surrogateescape")
def fetch(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()
@functools.cache
def tool(name):
    version, packed, url, digest, inner = TOOLS[name]
    blob = fetch(url)
    if hashlib.sha256(blob).hexdigest() != digest:
        raise Bad(f"{name} does not have its checksum")
    path = CACHE / name
    path.write_bytes(tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz").extractfile(inner).read() if packed else blob)
    path.chmod(0o700)
    return path, version
def run(program, *words, cwd=None):
    return subprocess.run([program, *words], cwd=cwd, capture_output=True, text=True, check=False)
def load_yaml(path):
    done = run(tool("yq")[0], "-o=json", path)
    try:
        data = json.loads(done.stdout) if done.returncode == 0 else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise Bad(f"{path} cannot be read")
    return data
def workflow_files(root):
    folder = Path(root) / ".github" / "workflows"
    files = [path for path in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]) if path.name != "actions.lock"] if folder.is_dir() else []
    if not files or any(path.is_symlink() or not path.is_file() for path in files):
        raise Bad("there is no workflow" if not files else "a workflow cannot be read")
    return files
def events_of(data):
    on = data.get("on", data.get(True))
    return {on: None} if isinstance(on, str) else {n: None for n in on if isinstance(n, str)} if isinstance(on, list) else on if isinstance(on, dict) else {}
def walk_uses(node):
    if isinstance(node, dict):
        if "uses" in node:
            yield node["uses"]
        for child in node.values():
            yield from walk_uses(child)
    elif isinstance(node, list):
        for child in node:
            yield from walk_uses(child)
def is_public():
    path = os.environ.get("GITHUB_EVENT_PATH")
    repo = {}
    if path and Path(path).is_file():
        try:
            repo = json.loads(Path(path).read_text()).get("repository") or {}
        except (OSError, json.JSONDecodeError):
            repo = {}
    if "private" in repo:
        return not repo["private"]
    if repo.get("visibility"):
        return repo["visibility"] != "private"
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return True
    return os.environ.get("WORKFLOWS_PUBLIC", "public").lower() != "private"
def hosted(job):
    runs = job.get("runs-on")
    if isinstance(runs, str) and "matrix." in runs:
        key = runs.split("matrix.", 1)[1].split("}", 1)[0].strip()
        runs = ((job.get("strategy") or {}).get("matrix") or {}).get(key, runs)
    labels = runs if isinstance(runs, list) else [runs]
    return all(isinstance(label, str) and HOSTED.match(label) and "self-hosted" not in label for label in labels)
def findings_from_tools(root, files):
    found, names = [], {path.name: str(path.relative_to(root)) for path in files}
    place = Path(tempfile.mkdtemp(prefix="workflows-yaml-"))
    copies = []
    for path in files:
        copy = place / path.name
        copy.write_text(path.read_text())
        copies.append(str(copy))
    options = ["-shellcheck=", "-pyflakes=", "-format", "{{json .}}", *copies]
    config_path = Path(root) / ".github" / "actionlint.yaml"
    config = None
    if config_path.is_file():
        labels = ((load_yaml(config_path).get("self-hosted-runner") or {}) if isinstance(load_yaml(config_path).get("self-hosted-runner"), dict) else {}).get("labels") or []
        if not isinstance(labels, list) or not all(isinstance(label, str) and re.fullmatch(r"[\w.-]+", label) for label in labels):
            raise Bad("the runner labels cannot be read")
        if labels:
            config = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
            config.write("self-hosted-runner:\n  labels:\n" + "".join(f"    - {label}\n" for label in labels))
            config.close()
            options = ["-config-file", config.name, *options]
    done = run(tool("actionlint")[0], *options, cwd=place)
    if config:
        Path(config.name).unlink(missing_ok=True)
    if done.returncode not in (0, 1) or (done.returncode and not done.stdout.strip()):
        raise Bad("a workflow cannot be read")
    for error in json.loads(done.stdout or "[]"):
        if error.get("kind") == "syntax-check":
            raise Bad(error.get("message") or "a workflow cannot be read")
        found.append(("actionlint", names.get(Path(error.get("filepath", "")).name, ""), error.get("kind", ""), error.get("message", "")))
    done = run(tool("zizmor")[0], "--offline", "--strict-collection", "--no-config", "--no-ignores", "--format=json-v1", *[str(p) for p in files], cwd=root)
    if done.returncode in (1, 2, 3) or (done.returncode and "[" not in done.stdout):
        raise Bad("a workflow cannot be read")
    for error in json.loads(done.stdout[done.stdout.find("["):] or "[]"):
        path = ""
        try:
            path = error["locations"][0]["symbolic"]["key"]["Local"]["verbatim_path"]
        except (KeyError, IndexError, TypeError):
            path = ""
        found.append(("zizmor", names.get(Path(path).name, path), error.get("ident", ""), error.get("desc", "")))
    return found
def remote_text(owner, repo, commit, name):
    try:
        return fetch(f"https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{name}").decode()
    except OSError:
        return None
def load_text(text):
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as handle:
        handle.write(text)
        path = Path(handle.name)
    try:
        return load_yaml(path)
    finally:
        path.unlink(missing_ok=True)
def check_uses(root, uses, seen, remote=None):
    if not isinstance(uses, str):
        raise Bad("uses is not a string")
    if uses in seen:
        return
    seen.add(uses)
    if uses.startswith(("./", "$/")):
        rel = uses[2:]
        if remote:
            owner, repo, commit = remote
            text = remote_text(owner, repo, commit, rel) or remote_text(owner, repo, commit, f"{rel}/action.yml") or remote_text(owner, repo, commit, f"{rel}/action.yaml")
            if text is None:
                raise Bad(f"an action cannot be read: {uses}")
            data = load_text(text)
        else:
            path = Path(root) / rel
            if path.is_file() and path.suffix in {".yml", ".yaml"}:
                data = load_yaml(path)
            else:
                found = next((path / name for name in ("action.yml", "action.yaml") if (path / name).is_file()), None)
                if found is None:
                    raise Bad(f"an action cannot be read: {uses}")
                data = load_yaml(found)
        for child in walk_uses(data):
            check_uses(root, child, seen, remote)
        return
    if uses.startswith("docker://"):
        if "@sha256:" not in uses:
            raise Bad(f"an action without a full commit: {uses}")
        return
    if not PINNED.fullmatch(uses):
        raise Bad(f"an action without a full commit: {uses}")
    spec, _, commit = uses.partition("@")
    owner, repo, rest = spec.split("/")[0], spec.split("/")[1], "/".join(spec.split("/")[2:])
    names = [rest] if rest.endswith((".yml", ".yaml")) else ([f"{rest}/action.yml", f"{rest}/action.yaml"] if rest else ["action.yml", "action.yaml"])
    text = next((got for name in names if (got := remote_text(owner, repo, commit, name))), None)
    if text is None:
        raise Bad(f"an action cannot be read: {uses}")
    for child in walk_uses(load_text(text)):
        check_uses(root, child, seen, (owner, repo, commit))
def check_lock(root):
    lock = Path(root) / ".github" / "workflows" / "actions.lock"
    if not lock.exists():
        return False
    if lock.is_symlink() or not lock.is_file():
        raise Bad("the lock cannot be read")
    done = run(tool("actions-lock")[0], "--verify", "--json", cwd=root)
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
    elif Path(name).is_file():
        text = Path(name).read_text()
    else:
        return {}
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Bad(f"{name} is not toml: {error}") from error
def exceptions(today):
    data = read_toml("", ".github/workflow-exceptions.toml")
    entries = data.get("finding", [])
    if (data and set(data) - {"finding"}) or not isinstance(entries, list):
        raise Bad("the list of exceptions cannot be read")
    allowed = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "reason", "until"} or not all(isinstance(entry[k], str) and entry[k].strip() for k in entry):
            raise Bad("an exception needs id, reason and until")
        last = datetime.date.fromisoformat(entry["until"])
        if last < today:
            raise Bad(f"an exception is expired: {entry['id']}")
        if last > today + datetime.timedelta(days=60):
            raise Bad(f"an exception is stale: {entry['id']}")
        allowed.append(entry["id"])
    return allowed
def required_jobs(commit):
    data = read_toml(commit or "", ".github/required-jobs.toml")
    jobs = data.get("jobs", [])
    if data and (set(data) - {"jobs"} or not isinstance(jobs, list) or not all(isinstance(name, str) and name for name in jobs)):
        raise Bad("the list of required jobs cannot be read")
    return jobs
def skipped(data, job):
    events, pull = events_of(data), events_of(data).get("pull_request")
    return "pull_request" not in events or (isinstance(pull, dict) and ({"paths", "paths-ignore"} & pull.keys())) or "if" in job
def blob(commit, name):
    try:
        return git("cat-file", "blob", f"{commit}:{name}")
    except Bad:
        return None
def shared_problems(base, head):
    if not base or blob(base, "checks.toml") is None or blob(base, "tests.py") is None:
        return []
    found = []
    if blob(head, "checks.toml") is None:
        found.append("checks.toml is gone")
    if blob(head, "tests.py") is None:
        found.append("tests.py is gone")
    allow = read_toml("", ".github/shared-change.toml")
    for name in ("tests.py", "test_tests.py"):
        old, new = blob(base, name), blob(head, name)
        if old and new and old != new and not (isinstance(allow.get(name.replace(".", "_")), str) and allow.get(name.replace(".", "_")).strip()):
            found.append(f"{name} changed")
        elif old and new is None and name != "tests.py":
            found.append(f"{name} is gone")
    try:
        listed = tomllib.loads(blob(base, "checks.toml") or "").get("checks") or {}
        now_text = blob(head, "checks.toml")
        now = tomllib.loads(now_text).get("checks") or {} if now_text else {}
    except tomllib.TOMLDecodeError:
        return [*found, "checks.toml cannot be read"]
    for name, spec in listed.items():
        if name not in now or not Path(name).is_dir():
            found.append(f"the check {name} is gone")
        elif any(test not in (now[name].get("tests") or []) for test in spec.get("tests") or []):
            found.append(f"a test of {name} is gone")
    return found
def snapshot(commit):
    place = Path(tempfile.mkdtemp(prefix="workflows-base-"))
    for name in git("ls-tree", "-r", "--name-only", commit, ".github").splitlines():
        target = place / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(git("cat-file", "blob", f"{commit}:{name}"))
    subprocess.run(["git", "init", "-q"], cwd=place, check=False, capture_output=True)
    return place
def collect(root):
    files = workflow_files(root)
    trees = {path: load_yaml(path) for path in files}
    locked = check_lock(root)
    problems, names, jobs, public, seen = findings_from_tools(root, files), {}, {}, is_public(), set()
    problems = [item for item in problems if item[2] != "self-repository"]
    for path, data in trees.items():
        if any(not isinstance(uses, str) for uses in walk_uses(data)):
            raise Bad("uses is not a string")
        rel, text = str(path.relative_to(root)), path.read_text()
        if "permissions" not in data:
            problems.append(("workflows", rel, "permissions", "a workflow without permissions"))
        if any(WRITE.search(line.split("#", 1)[0]) and "#" not in line for line in text.splitlines()):
            problems.append(("workflows", rel, "permissions", "may write without a word why"))
        if "pull_request_target" in events_of(data):
            problems.append(("workflows", rel, "pull_request_target", "a workflow with pull_request_target"))
        for job_id, job in (data.get("jobs") or {}).items():
            if not isinstance(job, dict):
                raise Bad(f"{path} cannot be read")
            name = job.get("name") if isinstance(job.get("name"), str) else job_id
            names.setdefault(name, []).append(rel)
            jobs[name] = (data, job)
            if "continue-on-error" in job and job.get("continue-on-error") is not False:
                problems.append(("workflows", rel, "continue-on-error", "continue-on-error on a job"))
            if public and "runs-on" in job and not hosted(job):
                problems.append(("workflows", rel, "self-hosted", "a public repository on a machine of our own"))
            if any(not isinstance(uses, str) for uses in walk_uses(job)):
                raise Bad("uses is not a string")
        if not locked:
            for uses in walk_uses(data):
                try:
                    check_uses(root, uses, seen)
                except Bad as error:
                    problems.append(("workflows", rel, "uses", str(error)))
    for name, places in names.items():
        if len(places) > 1:
            problems.append(("workflows", ",".join(places), "same-name", f"two checks with the same name: {name}"))
    return files, problems, jobs
def look(base, head):
    today = datetime.date.today()
    files, problems, jobs = collect(Path("."))
    for name in required_jobs(base):
        if name not in jobs:
            problems.append(("workflows", "", "required", f"a required job is not there: {name}"))
        elif skipped(*jobs[name]):
            problems.append(("workflows", "", "required", f"a required job is skipped for some pull requests: {name}"))
    head_ids = [f"{a}:{b}:{c}:{d}" for a, b, c, d in problems]
    try:
        base_ids = [f"{a}:{b}:{c}:{d}" for a, b, c, d in collect(snapshot(base))[1]] if base else head_ids
    except Bad:
        base_ids = []
    remain, base_count, used = Counter(head_ids), Counter(base_ids), []
    for item in exceptions(today):
        if remain[item] == 0:
            raise Bad(f"an exception is for a finding that is gone: {item}")
        if base_count[item] > 0:
            remain[item] -= 1
            base_count[item] -= 1
            used.append(item)
    rest = [item for item, count in remain.items() for _ in range(count)]
    extra = shared_problems(base, head)
    print(f"Looked at {len(files)} workflow files")
    print(f"actionlint {tool('actionlint')[1]}, zizmor {tool('zizmor')[1]}, yq {tool('yq')[1]}, actions-lock {tool('actions-lock')[1]}")
    print(f"Entries of the list that were used: {len(used)}")
    print(*[f"used: {item}" for item in used], *rest, *extra, sep="\n")
    return bool(rest or extra)
def main():
    try:
        merge = re.fullmatch(r"refs/pull/(\d+)/merge", os.environ.get("GITHUB_REF", ""))
        base, head = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("HEAD^1", "HEAD") if merge else ((sys.argv[1], "HEAD") if len(sys.argv) == 2 else ("", "HEAD"))
        if base:
            git("rev-parse", "--verify", base)
            git("rev-parse", "--verify", head)
        return look(base, head)
    except (Bad, ValueError) as error:
        print(str(error), file=sys.stderr)
        return True
if __name__ == "__main__":
    sys.exit(main())
