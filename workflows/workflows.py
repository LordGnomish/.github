#!/usr/bin/env python3
"""Looks at the workflows of a repository, and is red if one of them is not right. It only reads."""

import datetime, functools, hashlib, io, itertools, json, os, re, subprocess, sys, tarfile, tempfile, tomllib, urllib.request
from collections import Counter
from pathlib import Path

WRITE_LINE = re.compile(r"^\s*[\w-]+:\s*write\s+#\s*\S+(?:\s+\S+)+\s*$")
MATRIX = re.compile(r"^\$\{\{\s*matrix\.([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}$")
EXPRESSION = re.compile(r"\$\{\{(?:'[^']*'|[^'])*?\}\}")  # a text in quotes can hold }} too
ANY = object()  # a piece of a name that can be any text, also an empty one
LOCAL_JOB = re.compile(r"^\$/\.github/workflows/[A-Za-z0-9._-]+\.yml$")
LOCAL_STEP = re.compile(r"^\$/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
HOSTED = {"ubuntu-latest", "ubuntu-24.04", "ubuntu-24.04-arm", "ubuntu-22.04", "ubuntu-22.04-arm", "ubuntu-26.04", "ubuntu-slim",
          "windows-latest", "windows-2025", "windows-2022", "windows-11-arm", "macos-latest", "macos-26", "macos-15", "macos-14", "macos-26-intel", "macos-15-intel"}
TOOLS = {
    "actionlint": ("1.7.12", True, "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz",
                   "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8", "actionlint"),
    "zizmor": ("1.33.1", True, "https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-x86_64-unknown-linux-gnu.tar.gz",
               "3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43", "zizmor"),
    "yq": ("4.55.1", False, "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64",
           "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9", ""),
    "actions-lock": ("0.5.1", False, "https://github.com/github/gh-actions-lock/releases/download/v0.5.1/linux-amd64",
                     "94009f287cfcc046ff371824824c203a8a44c981ca2dac344052744897c29c3a", ""),
}
WORK = tempfile.TemporaryDirectory(prefix="workflows-")  # it goes away at the end: a machine of our own is not thrown away after a run
QUESTION = "--verify"  # this one asks GitHub, too


class Bad(Exception):
    """Something that is red, in words."""


def git(*words):
    done = subprocess.run(["git", *words], capture_output=True, check=False)
    if done.returncode:
        raise Bad(done.stderr.decode(errors="replace") or "git")
    return done.stdout.decode(errors="surrogateescape")


def fetch(url):
    return urllib.request.urlopen(url, timeout=60).read()


@functools.cache
def tool(name):
    version, packed, url, digest, inner = TOOLS[name]
    blob = fetch(url)
    if hashlib.sha256(blob).hexdigest() != digest:
        raise Bad(f"{name} does not have its checksum")
    path = Path(WORK.name, name)
    path.write_bytes(tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz").extractfile(inner).read() if packed else blob)
    path.chmod(0o700)
    return path, version


def run(program, *words, cwd=None, env=None):
    return subprocess.run([program, *words], cwd=cwd, env=env, capture_output=True, text=True, check=False)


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


def action_files(root):
    paths = [*Path(root).rglob("action.yml"), *Path(root).rglob("action.yaml")]
    return [path for path in sorted(paths) if ".git" not in path.parts and path.is_file() and not path.is_symlink()]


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
    path, repo = os.environ.get("GITHUB_EVENT_PATH"), {}
    if path and Path(path).is_file():
        try:
            repo = json.loads(Path(path).read_text()).get("repository") or {}
        except (OSError, json.JSONDecodeError):
            repo = {}
    if "private" in repo or repo.get("visibility"):
        return not repo["private"] if "private" in repo else repo["visibility"] != "private"
    return os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("WORKFLOWS_PUBLIC", "public").lower() != "private"


def matrix_of(job):
    strategy = job.get("strategy")
    return strategy.get("matrix") if isinstance(strategy, dict) else strategy  # it can be an expression, and then nobody knows it


def has_expression(value):
    if isinstance(value, str):
        return EXPRESSION.search(value) is not None
    if isinstance(value, list):
        return any(has_expression(item) for item in value)
    if isinstance(value, dict):
        return any(has_expression(item) for item in value.values())
    return False


def value_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return format(value, ".15G")
    if isinstance(value, (dict, list)):
        items = value.values() if isinstance(value, dict) else value
        return ", ".join(filter(None, (value_text(item) for item in items)))
    return str(value)


def value_of(combo, key):
    """The value of ${{ matrix.KEY }}: GitHub does not look at small and capital letters. An empty text when it is not there."""
    return next((value for name, value in combo.items() if str(name).lower() == key.lower()), "")


def comparable(value, others):
    """Is it plain which of the others are the same as this value? Not for two kinds: GitHub says that "1", 1 and true are the same."""
    kinds = {"text" if isinstance(one, str) else "truth" if isinstance(one, bool) else "number" if isinstance(one, (int, float)) else None
             for one in (value, *others)}
    return len(kinds) == 1 and None not in kinds and not has_expression([value, *others])


def fits(combo, entry, keys):
    """Has this combination the same value for each key of the lists that the entry names? Small and capital letters are the same."""
    return all(value_text(combo[key]).lower() == value_text(value).lower() for key, value in entry.items() if key in keys)


def combinations_of(job):
    """Combinations and the keys whose values are shown, or None when they cannot be known."""
    if "strategy" not in job:
        return [({}, [])]
    strategy = job["strategy"]
    if not isinstance(strategy, dict):
        return None
    if "matrix" not in strategy:
        return [({}, [])]
    matrix = matrix_of(job)
    if not isinstance(matrix, dict):
        return None
    include, exclude = matrix.get("include", []), matrix.get("exclude", [])
    if not isinstance(include, list):
        return None
    if not isinstance(exclude, list):
        return None
    if any(not isinstance(entry, dict) for entry in include + exclude):
        return None
    if any(not entry for entry in include + exclude):
        return None
    keys = [key for key in matrix if key not in ("include", "exclude")]
    if any(not set(entry) <= set(keys) for entry in exclude):
        return None  # GitHub does not take such a workflow
    if any(not isinstance(matrix[key], list) for key in keys):
        return None
    if any(key in keys and not comparable(value, matrix[key]) for entry in include + exclude for key, value in entry.items()):
        return None  # nobody knows to which combinations such an entry belongs
    combos = []
    for values in itertools.product(*(matrix[key] for key in keys)):
        combo = dict(zip(keys, values))
        if any(fits(combo, entry, keys) for entry in exclude):
            continue
        combos.append(combo)
        if len(combos) > 256:
            return None
    if not keys and include:
        combos = []
    alone = []
    for entry in include:
        if not keys:
            alone.append(dict(entry))
        else:
            matches = [combo for combo in combos if fits(combo, entry, keys)]
            if not matches:
                alone.append(dict(entry))
            else:
                for combo in matches:
                    combo.update({key: value for key, value in entry.items() if key not in keys})
        if len(combos) + len(alone) > 256:
            return None
    return [(combo, keys) for combo in combos] + [(combo, list(combo)) for combo in alone]


def matrix_values(job, text):
    """The values of one matrix expression, in the order of the combinations."""
    found = MATRIX.fullmatch(text.strip()) if isinstance(text, str) else None
    if not found:
        return None
    combos = combinations_of(job)
    if combos is None:
        return None
    values = [value_of(combo, found[1]) for combo, _ in combos]
    return values if all(type(value) in (str, int, float) and value != "" for value in values) else None

def labels_of(job, runs):
    if isinstance(runs, str):
        runs = matrix_values(job, runs) if MATRIX.fullmatch(runs.strip()) else [runs]
    return runs if isinstance(runs, list) and all(isinstance(item, str) for item in runs) else None


def runner_ok(job, public):
    runs, labels = job.get("runs-on"), labels_of(job, job.get("runs-on"))
    if not labels: return False
    if public: return all(label in HOSTED for label in labels)
    if isinstance(runs, str):
        return all(label == "self-hosted" for label in labels) if MATRIX.fullmatch(runs.strip()) else runs == "self-hosted"
    return isinstance(runs, list) and "self-hosted" in labels and not any(label in HOSTED or "${{" in label for label in labels)


def write_counts(data, text):
    writes, write_all = 0, False

    def walk(node):
        nonlocal writes, write_all
        if isinstance(node, dict):
            perm = node.get("permissions")
            if perm == "write-all": write_all = True
            elif isinstance(perm, dict): writes += sum(1 for value in perm.values() if value == "write")
            for child in node.values(): walk(child)
        elif isinstance(node, list):
            for child in node: walk(child)

    walk(data)
    reasons, depth = 0, None
    for line in text.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        depth = None if depth is not None and line.strip() and indent <= depth else depth
        depth = indent if re.match(r"^\s*permissions:\s*(#.*)?$", line) else depth
        reasons += depth is not None and bool(WRITE_LINE.fullmatch(line))
    return writes, reasons, write_all


def tool_error(text):
    said = next((line.strip() for line in (text or "").splitlines() if line.strip()), "a workflow cannot be read")[:180]
    return said.replace(os.environ.get("GH_TOKEN") or "\0", "***").replace(os.environ.get("GITHUB_TOKEN") or "\0", "***")


def clean_tree(root):
    place, skip = Path(tempfile.mkdtemp(dir=WORK.name)), Path(root) / ".github" / "actionlint.yaml"
    for path in Path(root).rglob("*"):
        if ".git" in path.relative_to(root).parts or path == skip or path.is_symlink() or not path.is_file(): continue
        (place / path.relative_to(root)).parent.mkdir(parents=True, exist_ok=True)
        (place / path.relative_to(root)).write_bytes(path.read_bytes())
    subprocess.run(["git", "init", "-q"], cwd=place, check=False, capture_output=True)
    return place


def findings_from_tools(root, files):
    found, names = [], {path.name: str(path.relative_to(root)) for path in files}
    tree = clean_tree(root)
    done = run(tool("actionlint")[0], "-shellcheck=", "-pyflakes=", "-format", "{{json .}}", *[str(path.relative_to(root)) for path in files], cwd=tree)
    if done.returncode not in (0, 1) or (done.returncode and not done.stdout.strip()): raise Bad(tool_error(done.stderr))
    for error in json.loads(done.stdout or "[]"):
        if error.get("kind") == "syntax-check": raise Bad(error.get("message") or "a workflow cannot be read")
        if error.get("kind") == "runner-label": continue
        # actionlint 1.7.12 does not know $/. These lines go away once a newer actionlint knows the form.
        if unknown_dollar(root, error.get("kind", ""), error.get("message", "")):
            continue
        found.append(("actionlint", names.get(Path(error.get("filepath", "")).name, ""), error.get("kind", ""), error.get("message", "")))
    inputs = [str(path.relative_to(root)) for path in [*files, *action_files(root)]]
    done = run(tool("zizmor")[0], "--offline", "--strict-collection", "--no-config", "--no-ignores", "--format=json-v1", *inputs, cwd=tree)
    if done.returncode in (1, 2, 3) or (done.returncode and "[" not in done.stdout): raise Bad(tool_error(done.stderr))
    for error in json.loads(done.stdout[done.stdout.find("["):] or "[]"):
        path = (((error.get("locations") or [{}])[0].get("symbolic") or {}).get("key") or {}).get("Local", {}).get("verbatim_path", "")
        found.append(("zizmor", names.get(Path(path).name, path), error.get("ident", ""), error.get("desc", "")))
    return found


def check_lock(root):
    lock = Path(root) / ".github" / "workflows" / "actions.lock"
    if not lock.exists(): raise Bad("there is no .github/workflows/actions.lock. Make one with: gh actions-lock")
    if lock.is_symlink() or not lock.is_file(): raise Bad("the lock cannot be read")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token: raise Bad("gh-actions-lock --verify needs GH_TOKEN. Set GH_TOKEN to github.token in the calling job.")
    done = run(tool("actions-lock")[0], QUESTION, "--json", cwd=root, env={**os.environ, "GH_TOKEN": token})
    try:
        report = json.loads(done.stdout) if done.returncode != 2 and done.stdout.strip() else None
    except json.JSONDecodeError:
        report = None
    if not isinstance(report, dict): raise Bad(f"the lock cannot be read: {tool_error(done.stderr)}")
    if done.returncode == 0 and report.get("valid") is True: return
    findings = report.get("findings") if isinstance(report.get("findings"), list) else []
    silent = [str(item.get("detail")) for item in findings if isinstance(item, dict) and item.get("category") == "repo-unavailable"]
    raise Bad(f"GitHub did not answer, so nobody knows whether the lock fits: {tool_error(silent[0])}" if silent else "the lock does not fit, or a workflow stands outside of it")


def read_toml(commit, name):
    if (commit and not git("ls-tree", "--full-tree", commit, name)) or (not commit and not Path(name).is_file()):
        return {}
    try:
        return tomllib.loads(git("cat-file", "blob", f"{commit}:{name}") if commit else Path(name).read_text())
    except tomllib.TOMLDecodeError as error:
        raise Bad(f"{name} is not toml: {error}") from error


def exceptions(today):
    data = read_toml("", ".github/workflow-exceptions.toml")
    entries = data.get("finding", [])
    if (data and set(data) - {"finding"}) or not isinstance(entries, list): raise Bad("the list of exceptions cannot be read")
    allowed = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"id", "reason", "until"} or not all(isinstance(entry[k], str) and entry[k].strip() for k in entry):
            raise Bad("an exception needs id, reason and until")
        last = datetime.date.fromisoformat(entry["until"])
        if last < today or last > today + datetime.timedelta(days=60):
            raise Bad(f"an exception is {'expired' if last < today else 'stale'}: {entry['id']}")
        allowed.append(entry["id"])
    return allowed


def snapshot(commit):
    place = Path(tempfile.mkdtemp(dir=WORK.name))
    for name in git("ls-tree", "-r", "--name-only", commit).splitlines():
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        blob = subprocess.run(["git", "cat-file", "blob", f"{commit}:{name}"], capture_output=True, check=False)
        if blob.returncode: raise Bad("the base cannot be read")
        (place / name).write_bytes(blob.stdout)
    subprocess.run(["git", "init", "-q"], cwd=place, check=False, capture_output=True)
    return place


def local_path(root, rel):
    path = Path(root)
    for part in Path(rel).parts:
        path = path / part
        if part in (".", "..") or path.is_symlink(): return None
    return path if path.resolve().is_relative_to(Path(root).resolve()) else None


def called_ok(root, uses):
    if isinstance(uses, str) and LOCAL_JOB.fullmatch(uses):
        path = local_path(root, uses[2:]); return path is not None and path.is_file()
    return isinstance(uses, str) and bool(re.fullmatch(r"LordGnomish/\.github/\.github/workflows/[A-Za-z0-9._-]+\.yml@[0-9a-f]{40}", uses))


def step_ok(root, uses):
    if not isinstance(uses, str) or not uses.startswith(("$/", "./")):
        return True
    path = local_path(root, uses[2:]) if LOCAL_STEP.fullmatch(uses) else None
    return path is not None and path.is_dir() and any((path / name).is_file() and not (path / name).is_symlink() for name in ("action.yml", "action.yaml"))


def unknown_dollar(root, kind, message):
    call = re.match(r'^reusable workflow call "(\$/[^"]+)" at "uses" is not following the format', message)
    action = re.match(r'^specifying action "(\$/[^"]+)" in invalid format because ref is missing', message)
    if kind == "workflow-call": return bool(call and called_ok(root, call[1]))
    return bool(kind == "action" and action and step_ok(root, action[1]))


def pieces_of(parts):
    pieces = []
    for part in parts:
        if part is ANY:
            pieces.append(ANY)
        elif part:
            if pieces and isinstance(pieces[-1], str):
                pieces[-1] += part
            else:
                pieces.append(part)
    return tuple(pieces) if pieces else ("",)


def plain_name(name, combo, keys):
    shown = []
    for key in keys:
        value = combo.get(key)
        if has_expression(value):
            start = name + " (" + ", ".join(shown)
            if shown:
                start += ", "
            return pieces_of([start, ANY])
        text = value_text(value)
        if text:
            shown.append(text)
    full = name + (" (" + ", ".join(shown) + ")" if shown else "")
    if len(full) > 100:
        full = full[:97] + "..."
    return (full,)


def expression_name(name, combo):
    parts, last = [], 0
    for found in EXPRESSION.finditer(name):
        parts.append(name[last:found.start()])
        matrix_value = MATRIX.fullmatch(found[0])
        if matrix_value is None:
            parts.append(ANY)
        else:
            value = value_of(combo, matrix_value[1])
            parts.append(ANY if has_expression(value) else value_text(value))
        last = found.end()
    parts.append(name[last:])
    if all(part is not ANY for part in parts):
        return ("".join(parts).strip(),)
    parts[0] = parts[0].lstrip()
    parts[-1] = parts[-1].rstrip()
    return pieces_of(parts)


def names_of(job_id, job):
    """One tuple of name pieces for every combination, or None for an unknown matrix."""
    combos = combinations_of(job)
    if combos is None:
        return None
    name = job["name"] if isinstance(job.get("name"), str) else str(job_id)
    with_expression = EXPRESSION.search(name) is not None
    names = []
    for combo, keys in combos:
        pieces = expression_name(name, combo) if with_expression else plain_name(name, combo, keys)
        if "uses" in job:
            pieces = pieces_of([*pieces, " / ", ANY])
        names.append(pieces)
    return names

def next_signs(pieces, left):
    """What can come next in a name: a sign or ANY with the rest behind it. At the end of the name the rest is None."""
    if left:
        return [(left[0], (pieces, left[1:]))]
    if not pieces:
        return [("", None)]
    if pieces[0] is ANY:
        return [(ANY, (pieces, "")), *next_signs(pieces[1:], "")]
    return next_signs(pieces[1:], pieces[0])

def same_name(one, two):
    """Can both names be the same text? It goes through both at once, one sign after the other."""
    waiting, seen = [((one, ""), (two, ""))], set()
    while waiting:
        if (both := waiting.pop()) in seen: continue
        seen.add(both)
        for sign, rest in next_signs(*both[0]):
            for other, other_rest in next_signs(*both[1]):
                if rest is None and other_rest is None: return True
                if rest is not None and other_rest is not None and (sign is ANY or other is ANY or sign == other): waiting.append((rest, other_rest))
    return False

def names_match(one, two):
    if ANY in one or ANY in two:
        return same_name(one, two)
    return one == two


def pairs_with_same_name(jobs):
    problems = []
    ordered = sorted(jobs, key=lambda job: job[:2])
    for one, two in itertools.combinations(ordered, 2):
        if not any(names_match(name, other) for name in one[3] for other in two[3]):
            continue
        paths = ",".join(dict.fromkeys([one[0], two[0]]))
        first = f"{one[2]} ({one[0]}, job {one[1]})"
        second = f"{two[2]} ({two[0]}, job {two[1]})"
        problems.append(("workflows", paths, "same-name", f"two checks with the same name: {first} and {second}"))
    return problems


def collect(root):
    files = workflow_files(root)
    trees = {path: load_yaml(path) for path in files}
    if any("uses" in job and not called_ok(root, job.get("uses")) for data in trees.values() for job in (data.get("jobs") or {}).values() if isinstance(job, dict)):
        raise Bad("a called workflow that is not allowed")
    steps = [step for data in trees.values() for job in (data.get("jobs") or {}).values() if isinstance(job, dict) for step in job.get("steps") or []]
    for path in action_files(root):
        runs = load_yaml(path).get("runs")
        steps += (runs.get("steps") or []) if isinstance(runs, dict) else []
    if any(isinstance(step, dict) and "uses" in step and not step_ok(root, step.get("uses")) for step in steps):
        raise Bad("a same-repository action that is not allowed")
    check_lock(root)
    problems, names, public = findings_from_tools(root, files), [], is_public()
    for path, data in trees.items():
        if any(not isinstance(uses, str) for uses in walk_uses(data)): raise Bad("uses is not a string")
        rel, text = str(path.relative_to(root)), path.read_text()
        if "permissions" not in data: problems.append(("workflows", rel, "permissions", "a workflow without permissions"))
        writes, reasons, write_all = write_counts(data, text)
        if write_all or writes != reasons: problems.append(("workflows", rel, "permissions", "may write without a word why"))
        if "pull_request_target" in events_of(data): problems.append(("workflows", rel, "pull_request_target", "a workflow with pull_request_target"))
        called_only = set(events_of(data)) == {"workflow_call"}
        own_names = []
        for job_id, job in (data.get("jobs") or {}).items():
            if not isinstance(job, dict): raise Bad(f"{path} cannot be read")
            name = job["name"] if isinstance(job.get("name"), str) else str(job_id)
            key = str(job_id)
            job_names = names_of(job_id, job)
            where = f"{name} ({rel}, job {key})"
            if job_names is None:
                message = f"the names of the checks of this matrix cannot be known: {where}"
                problems.append(("workflows", rel, "same-name", message))
            else:
                if any(names_match(one, two) for one, two in itertools.combinations(job_names, 2)):
                    message = f"two checks with the same name in one matrix: {where}"
                    problems.append(("workflows", rel, "same-name", message))
                own_names.append((rel, key, name, job_names))
            if "continue-on-error" in job and job.get("continue-on-error") is not False:
                problems.append(("workflows", rel, "continue-on-error", "continue-on-error on a job"))
            if "runs-on" in job and not runner_ok(job, public): problems.append(("workflows", rel, "runner", "a runner that is not allowed"))
        if called_only:
            problems += pairs_with_same_name(own_names)
        else:
            names += own_names
    problems += pairs_with_same_name(names)
    return files, problems


def look(base, head):
    today = datetime.date.today()
    files, problems = collect(Path("."))
    head_ids = [f"{a}:{b}:{c}:{d}" for a, b, c, d in problems]
    try:
        base_ids = [f"{a}:{b}:{c}:{d}" for a, b, c, d in collect(snapshot(base))[1]] if base else head_ids
    except Bad:
        base_ids = []
    remain, base_count, used = Counter(head_ids), Counter(base_ids), []
    for item in exceptions(today):
        if remain[item] == 0: raise Bad(f"an exception is for a finding that is gone: {item}")
        if base_count[item] > 0:
            remain[item] -= 1; base_count[item] -= 1; used.append(item)
    rest = [item for item, count in remain.items() for _ in range(count)]
    print(f"Looked at {len(files)} workflow files\nactionlint {tool('actionlint')[1]}, zizmor {tool('zizmor')[1]}, yq {tool('yq')[1]}, actions-lock {tool('actions-lock')[1]}")
    print(f"Entries of the list that were used: {len(used)}", *[f"used: {item}" for item in used], *rest, sep="\n")
    return bool(rest)


def main():
    try:
        merge = re.fullmatch(r"refs/pull/(\d+)/merge", os.environ.get("GITHUB_REF", ""))
        base, head = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("HEAD^1", "HEAD") if merge else ((sys.argv[1], "HEAD") if len(sys.argv) == 2 else ("", "HEAD"))
        base and git("rev-parse", "--verify", base) and git("rev-parse", "--verify", head)
        return look(base, head)
    except (Bad, ValueError) as error:
        print(str(error), file=sys.stderr)
        return True


if __name__ == "__main__":
    sys.exit(main())
