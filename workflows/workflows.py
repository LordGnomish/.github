#!/usr/bin/env python3
"""Looks at the workflows, the actions and the shell scripts of a repository, and is red if one of them is not right. It only reads."""

import datetime, fnmatch, functools, glob, hashlib, io, itertools, json, math, os, re, subprocess, sys
import tarfile, tempfile, tomllib, urllib.request
from collections import Counter, namedtuple
from pathlib import Path

WRITE_LINE = re.compile(r"^\s*[\w-]+:\s*write\s+#\s*\S+(?:\s+\S+)+\s*$")
MATRIX = re.compile(r"^\$\{\{\s*matrix\.([A-Za-z_][A-Za-z0-9_-]*)\s*\}\}$")
EXPRESSION = re.compile(r"\$\{\{(?:'[^']*'|[^'])*?\}\}")  # a text in quotes can hold }} too
ANY = "\x1f"  # stands in a name for any text, also an empty one. No name has this sign, and Python takes it for a blank
Check = namedtuple("Check", "file key which name")  # one job as GitHub shows it: which says its combination, the name is in pieces
SKIPPED = "skipped"  # stands there for a job that does not run: one check for all of its combinations, and it counts as passed
PAIRS = 20  # so many pairs of two jobs, or of one matrix, are said one by one
NEVER = "no exception can be for them"
MORE = f"more pairs with the same name, and {NEVER}"
LOCAL_JOB = re.compile(r"^\$/\.github/workflows/[A-Za-z0-9._-]+\.yml$")
LOCAL_STEP = re.compile(r"^\$/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
HOSTED = {"ubuntu-latest", "ubuntu-24.04", "ubuntu-24.04-arm", "ubuntu-22.04", "ubuntu-22.04-arm", "ubuntu-26.04", "ubuntu-slim",
          "windows-latest", "windows-2025", "windows-2022", "windows-11-arm", "macos-latest", "macos-26", "macos-15", "macos-14", "macos-26-intel", "macos-15-intel"}
TOOLS = {
    "actionlint": ("1.7.12", True, "https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz",
                   "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8", "actionlint"),
    "zizmor": ("1.33.1", True, "https://github.com/zizmorcore/zizmor/releases/download/v1.33.1/zizmor-x86_64-unknown-linux-gnu.tar.gz",
               "3e6a301c7a820a2501915f5a9de8c0486da82bdec7965f068477538a98743d43", "zizmor"),
    "shellcheck": ("0.11.0", True,
                   "https://github.com/koalaman/shellcheck/releases/download/v0.11.0/shellcheck-v0.11.0.linux.x86_64.tar.xz",
                   "8c3be12b05d5c177a04c29e3c78ce89ac86f1595681cab149b65b97c4e227198", "shellcheck-v0.11.0/shellcheck"),
    "yq": ("4.55.1", False, "https://github.com/mikefarah/yq/releases/download/v4.55.1/yq_linux_amd64",
           "6e92be74575f4a03255b0aff9f7fcba37071a26c955387d4f62ca21ed4e190e9", ""),
    "actions-lock": ("0.5.1", False, "https://github.com/github/gh-actions-lock/releases/download/v0.5.1/linux-amd64",
                     "94009f287cfcc046ff371824824c203a8a44c981ca2dac344052744897c29c3a", ""),
}
WORK = tempfile.TemporaryDirectory(prefix="workflows-")  # it goes away at the end: a machine of our own is not thrown away after a run
QUESTION = "--verify"  # this one asks GitHub, too
ENDINGS = ".sh", ".bash"
# The first line of a shell script. For a shell that it does not know, shellcheck is red by itself. In Rust a file can begin with #![
FIRST_LINE = re.compile(rb"#!(?!\[)[^\n]*\b(?:a|ba|c|da|fi|k|mk|tc|z)?sh\d*\b")
TOLD = re.compile(rb"(#[^#A-Za-z0-9\n]*)shellcheck")  # such a comment can tell shellcheck to be silent. With a capital letter it cannot
UNKNOWN = {2043, 2050, 2153, 2154, 2157, 2194}  # shellcheck knows neither the environment of a step nor the value of an expression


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
    path.write_bytes(tarfile.open(fileobj=io.BytesIO(blob), mode="r:*").extractfile(inner).read() if packed else blob)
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
    if any(has_expression(key) for key in itertools.chain(matrix, *include)):
        return None  # nobody knows which key that is
    keys = [key for key in matrix if key not in ("include", "exclude")]
    first = {key.lower(): key for key in reversed([*keys, *itertools.chain(*include)])}  # V and v are one key, written as it stands first
    same, exclude = ([{first.get(key.lower(), key): value for key, value in entry.items()} for entry in entries]
                     for entries in (include, exclude))
    if any(not set(entry) <= set(keys) for entry in exclude):
        return None  # GitHub does not take such a workflow
    if any(not isinstance(matrix[key], list) for key in keys):
        return None
    if math.prod(len(matrix[key]) for key in keys) > 1000:
        return None  # before the first combination is made: exclude can take almost all of a million away, and nobody waits for that
    if any(key in keys and not comparable(value, matrix[key]) for entry in same + exclude for key, value in entry.items()):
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
    for written, entry in zip(include, same):
        matches = [combo for combo in combos if fits(combo, entry, keys)]
        if not matches:
            alone.append(written)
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


def shown(text):
    """A text out of a file as the log may have it: it stays on its line, and GitHub does not take ##[ in it for a command."""
    return "".join(sign if sign.isprintable() else repr(sign)[1:-1] for sign in text).replace("##[", "## [")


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
    return found + findings_in_shell(root, tree, inputs)


def shell_of(data, job, step):
    """The shell that the step names, or its job, or the workflow. When nobody names one, it is pwsh on Windows and bash on the others."""
    for owner in step, *((node.get("defaults") or {}).get("run") or {} for node in (job, data)):
        if owner.get("shell"): return str(owner["shell"])
    windows = ["windows" in label.lower() for label in labels_of(job, job.get("runs-on")) or [""]]
    # A list has the labels of one machine, and a matrix has several machines. One of them without Windows is enough for bash.
    return "pwsh" if (any if isinstance(job.get("runs-on"), list) else all)(windows) else "bash"


def scripts_of(data):
    """Every script in the steps of a workflow or of an action: where it stands, its shell and its text."""
    jobs = {f"job {key}, ": job for key, job in (data.get("jobs") or {}).items()} | {"": data.get("runs") or {}}
    for where, job in jobs.items():
        for number, step in enumerate(job.get("steps") or [], 1):
            if "run" in step: yield f"{where}step {number}", shell_of(data, job, step), str(step["run"])


def findings_in_shell(root, tree, files):
    """What shellcheck says about every shell file and every step of these workflows and actions. Only our copy is changed, the tree."""
    found, scripts, steps = [], {}, Path(tempfile.mkdtemp(dir=WORK.name))  # in front of a finding stands its place in the order

    def add(path, name, text, *about):
        path.write_bytes(TOLD.sub(rb"\1Shellcheck", text))
        scripts[name] = len(scripts), *about

    for path in sorted(root.rglob("*")):
        name = path.relative_to(root)
        if ".git" in name.parts: continue
        if path.is_symlink():
            if path.name.endswith((*ENDINGS, "action.yml", "action.yaml")):
                found.append(((len(scripts),), ("workflows", str(name), "shell", "nobody can look at a link")))
        elif path.is_file() and (path.name.endswith(ENDINGS) or FIRST_LINE.match(path.read_bytes())):
            add(tree / name, f"./{name}", path.read_bytes(), str(name), "")  # without ./ a name can be an option, or - for the input
    for file in files:
        for where, shell, text in scripts_of(load_yaml(root / file)):
            program, words = Path(*shell.split()[:1]).name, shell.split()[1:]
            if program in ("bash", "sh"):
                # GitHub adds -e only when there are no words. Without it shellcheck asks for || exit behind every cd.
                stops = " -e" if not words or any(re.fullmatch("-[A-Za-z]*e[A-Za-z]*", word) for word in words) else ""
                text = EXPRESSION.sub(lambda one: re.sub(".", "_", one[0]), text)  # a line break stays, so the lines can be counted
                path = steps / f"step-{len(scripts)}"
                add(path, str(path), f"#!/bin/{program}{stops}\n{text}".encode(), file, f"{where}, ")
            elif program not in ("python", "pwsh", "powershell", "cmd"):
                found.append(((len(scripts),), ("workflows", file, "shell", f"nobody can look at a script for this shell: {shell}", where)))
    if scripts: found += answers_of_shellcheck(tree, scripts)
    return [finding for _, finding in sorted(found, key=lambda one: one[0])]


def answers_of_shellcheck(tree, scripts):
    """Each finding with its place in the order. An answer that is not whole never counts as no findings."""
    words = "--norc", "--external-sources", "--source-path=SCRIPTDIR", "--exclude=SC1090,SC1091", "--format=json1", "--"
    try:
        done = run(tool("shellcheck")[0], *words, *scripts, cwd=tree, env={})  # SHELLCHECK_OPTS and GHCRTS would count too
        if done.returncode not in (0, 1): raise Bad(tool_error(done.stderr or f"shellcheck has ended with {done.returncode}"))
        comments = json.loads(done.stdout)["comments"]  # it ends with 1 when there is one
        if done.returncode != bool(comments): raise ValueError(f"it has ended with {done.returncode} and {len(comments)} findings")
        for one in comments:
            number, file, where = scripts[one["file"]]
            if where and one["code"] in UNKNOWN: continue
            text = re.sub(r" on line \d+$", "", one["message"].removesuffix(".")).strip()  # an entry also fits when a line comes above
            place = f"{where}line {one['line'] - bool(where)}"
            yield (number, one["line"], one["column"], one["code"]), ("shellcheck", file, f"SC{one['code']}", text, place)
    except (ValueError, KeyError, TypeError) as error:
        raise Bad(f"nobody can read the answer of shellcheck: {type(error).__name__} {error}") from error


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
    for mode, name in re.findall(r"(\d+) blob \w+\t([^\0]+)\0", git("ls-tree", "-r", "-z", commit)):
        (place / name).parent.mkdir(parents=True, exist_ok=True)
        blob = subprocess.run(["git", "cat-file", "blob", f"{commit}:{name}"], capture_output=True, check=False)
        if blob.returncode: raise Bad("the base cannot be read")
        if mode == "120000": (place / name).symlink_to(os.fsdecode(blob.stdout))  # a link
        else: (place / name).write_bytes(blob.stdout)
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


def name_of(job_id, job):
    """The name as it stands in the file, without the blanks around it. When there is none, or an empty one, it is the key."""
    return value_text(job.get("name")).strip() or job_id


def plain_name(name, combo, keys):
    """The values stand behind the name, but no empty one, and GitHub cuts all of it at 100 signs."""
    values = [combo[key] for key in keys]
    if has_expression(values):
        return name[:97] + ANY  # it can be empty, and then not even the bracket is there
    shown = value_text(values)
    full = f"{name} ({shown})" if shown else name
    return full if len(full) <= 100 else full[:97] + "..."


def expression_name(name, combo):
    """GitHub does not write here what is in a list or a table, so that is not known."""
    def written(found):
        key = MATRIX.fullmatch(found[0])
        value = value_of(combo, key[1]) if key else found[0]
        return ANY if has_expression(value) or isinstance(value, (dict, list)) else value_text(value)
    return EXPRESSION.sub(written, name)


def without_blanks(text):
    """GitHub takes the blanks at both ends away. What nobody knows can be empty, and then the blanks behind it stand at the end."""
    known = text.strip()  # Python takes ANY for a blank, too
    before, after = text.split(known, 1) if known else (text, "")
    return ANY * (ANY in before) + known + ANY * (ANY in after)


def pieces_of(text):
    """Each ANY is a piece of its own, and so is every text around it."""
    return tuple(filter(None, re.split(f"({ANY})+", text)))


def names_of(job_id, job):
    """One tuple of name pieces for every combination, or None for an unknown matrix."""
    combos = combinations_of(job)
    if combos is None:
        return None
    name, names = name_of(job_id, job), []
    for combo, keys in combos:
        text = without_blanks(expression_name(name, combo) if has_expression(name) else plain_name(name, combo, keys))
        text = text or plain_name(job_id, combo, keys)  # an expression has come out empty, and that is no name
        names.append(pieces_of(text + " / " + ANY if "uses" in job else text))
    return names


def skipped_name(job_id, job):
    """The text in the file, for GitHub works nothing out. Nobody has seen what it makes of a long one, or of more than one line."""
    name = name_of(job_id, job)
    line = name.splitlines()[0]
    return pieces_of(name if name == line and len(name) <= 100 else without_blanks(line[:97] + ANY))


def checks_of(file, key, job):
    """Every check that GitHub can make out of this job. For an unknown matrix that is only the one of a job that does not run."""
    checks = []
    for (combo, _), name in zip(combinations_of(job) or [], names_of(key, job) or []):
        checks.append(Check(file, key, json.dumps(combo, sort_keys=True, separators=(",", ":")) if combo else "", name))
    if "if" in job or "needs" in job:
        checks.append(Check(file, key, SKIPPED, skipped_name(key, job)))
    return checks


def same_name(one, two):
    """Can both names be the same text?"""
    if ANY in one and ANY in two:  # each of them can hold the whole middle of the other, so only what is known at the ends has to fit
        ends = (one[0], two[0], str.startswith), (one[-1], two[-1], str.endswith)
        return all(ANY in (a, b) or fits_at(a, b) or fits_at(b, a) for a, b, fits_at in ends)
    form, text = (one, two) if ANY in one else (two, one)
    return fnmatch.fnmatchcase("".join(text), glob.escape("".join(form)).replace(ANY, "*"))


def same_pairs(checks):
    """Every pair whose names can be the same, in an order that the file does not change. A job that runs is not skipped as well."""
    done, known, unknown = [], {}, []
    for check in sorted(checks):
        if ANY in check.name:
            same, place = [one for one in done if same_name(one.name, check.name)], unknown
        else:
            place = known.setdefault(check.name, [])  # two jobs can have 65536 pairs, so this name is only looked up
            same = place + [one for one in unknown if same_name(one.name, check.name)]
        yield from ((one, check) for one in same if one[:2] != check[:2] or SKIPPED not in (one.which, check.which))
        done.append(check)
        place.append(check)


def words_for(check):
    where = ", ".join(filter(None, (check.file, f"job {check.key}", check.which)))
    return f"{''.join(check.name).replace(ANY, '…')} ({where})"


def pairs_with_same_name(checks):
    """One finding for each pair. When two jobs, or one matrix, have more than PAIRS of them, one more finding counts the rest."""
    found, count = [], Counter()
    for one, two in same_pairs(checks):
        count[one[:2], two[:2]] += 1
        if count[one[:2], two[:2]] <= PAIRS:
            found.append((one.file, two.file, f"two checks with the same name: {words_for(one)} and {words_for(two)}"))
    for ((file, key), (other, other_key)), number in count.items():
        if number > PAIRS:
            found.append((file, other, f"{MORE}: {number - PAIRS} of job {key} ({file}) and job {other_key} ({other})"))
    return [("workflows", ",".join(dict.fromkeys(files)), "same-name", words) for *files, words in found]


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
    problems, checks, public = findings_from_tools(root, files), [], is_public()
    for path, data in trees.items():
        if any(not isinstance(uses, str) for uses in walk_uses(data)): raise Bad("uses is not a string")
        rel, text = str(path.relative_to(root)), path.read_text()
        if "permissions" not in data: problems.append(("workflows", rel, "permissions", "a workflow without permissions"))
        writes, reasons, write_all = write_counts(data, text)
        if write_all or writes != reasons: problems.append(("workflows", rel, "permissions", "may write without a word why"))
        if "pull_request_target" in events_of(data): problems.append(("workflows", rel, "pull_request_target", "a workflow with pull_request_target"))
        called_only = set(events_of(data)) == {"workflow_call"}
        own = []
        for job_id, job in (data.get("jobs") or {}).items():
            if not isinstance(job, dict): raise Bad(f"{path} cannot be read")
            if combinations_of(job) is None:
                where = f"{name_of(job_id, job)} ({rel}, job {job_id})"
                problems.append(("workflows", rel, "same-name", f"the names of the checks of this matrix cannot be known, and {NEVER}: {where}"))
            own += checks_of(rel, job_id, job)
            if "continue-on-error" in job and job.get("continue-on-error") is not False:
                problems.append(("workflows", rel, "continue-on-error", "continue-on-error on a job"))
            if "runs-on" in job and not runner_ok(job, public): problems.append(("workflows", rel, "runner", "a runner that is not allowed"))
        if called_only:
            problems += pairs_with_same_name(own)
        else:
            checks += own
    problems += pairs_with_same_name(checks)
    return files, [tuple(map(shown, problem)) for problem in problems]


def look(base, head):
    today = datetime.date.today()
    files, problems = collect(Path("."))
    head_ids, places = [":".join(problem[:4]) for problem in problems], {}
    for item, problem in zip(head_ids, problems):
        places.setdefault(item, []).extend(f"    {place}" for place in problem[4:])
    try:
        base_ids = [":".join(problem[:4]) for problem in collect(snapshot(base))[1]] if base else head_ids
    except Bad:
        base_ids = []
    remain, base_count, used = Counter(head_ids), Counter(base_ids), []
    for item in exceptions(today):
        if remain[item] == 0: raise Bad(f"an exception is for a finding that is gone: {item}")
        if base_count[item] > 0 and NEVER not in item:
            remain[item] -= 1; base_count[item] -= 1; used.append(item)
    rest = [item for item, count in remain.items() for _ in range(count)]
    lines = [line for item in rest for line in (item, *places.pop(item, []))]  # all places stand below the first one
    print(f"Looked at {len(files)} workflow files", ", ".join(f"{name} {version}" for name, (version, *_) in TOOLS.items()), sep="\n")
    print(f"Entries of the list that were used: {len(used)}", *[f"used: {item}" for item in used], *lines, sep="\n")
    return bool(rest)


def main():
    try:
        merge = re.fullmatch(r"refs/pull/(\d+)/merge", os.environ.get("GITHUB_REF", ""))
        base, head = (sys.argv[1], sys.argv[2]) if len(sys.argv) >= 3 else ("HEAD^1", "HEAD") if merge else ((sys.argv[1], "HEAD") if len(sys.argv) == 2 else ("", "HEAD"))
        base and git("rev-parse", "--verify", base) and git("rev-parse", "--verify", head)
        return look(base, head)
    except (Bad, ValueError) as error:
        print(f"RED: {shown(str(error).strip())}", file=sys.stderr)
        return True


if __name__ == "__main__":
    sys.exit(main())
