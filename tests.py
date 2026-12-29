#!/usr/bin/env python3
"""Runs the tests of every shared check.

checks.toml names every check, its files, and its tests. This compares that list
with the source and with the tests that ran.
"""

import ast
import hashlib
import io
import json
import platform
import stat
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACTIONLINT = "1.7.12"
CONFIG = Path(".github/actionlint.yaml")
OTHER_CONFIG = (Path(".github/actionlint.yml"), Path("actionlint.yaml"), Path("actionlint.yml"))
ARCHIVES = {
    ("Linux", "x86_64"): ("linux_amd64", "8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8"),
    ("Linux", "aarch64"): ("linux_arm64", "325e971b6ba9bfa504672e29be93c24981eeb1c07576d730e9f7c8805afff0c6"),
}
RUNNER = r"""
import json, sys, unittest
class Report(unittest.TestResult):
    def __init__(self):
        super().__init__(); self.ran = []
    def startTest(self, test):
        super().startTest(test); self.ran.append(test.id())
suite = unittest.TestLoader().discover(".", pattern="test_*.py")
result = Report(); suite.run(result)
ids = lambda items: [item.id() if hasattr(item, "id") else item[0].id() for item in items]
with open(sys.argv[1], "w") as out:
    json.dump({"ran": result.ran, "failures": ids(result.failures), "errors": ids(result.errors), "skipped": ids(result.skipped), "expectedFailures": ids(result.expectedFailures), "unexpectedSuccesses": ids(result.unexpectedSuccesses)}, out)
"""

class Bad(Exception):
    """A form that is not allowed."""

def plain_name(name):
    return bool(name) and "/" not in name and "\\" not in name and not name.startswith(".") and all(c.isalnum() or c in "._-" for c in name)

def listed_checks():
    path = ROOT / "checks.toml"
    if path.is_symlink() or not path.is_file():
        raise Bad("checks.toml is missing or a link")
    checks = tomllib.loads(path.read_text()).get("checks")
    if not isinstance(checks, dict):
        raise Bad("checks.toml has no checks table")
    listed = {}
    for name, body in checks.items():
        if not plain_name(name):
            raise Bad(f"{name} is not one plain folder name")
        if not isinstance(body, dict) or set(body) != {"files", "tests"}:
            raise Bad(f"{name} must name its files and its tests")
        files, tests = body["files"], body["tests"]
        if not isinstance(files, list) or not isinstance(tests, list) or not all(isinstance(one, str) for one in [*files, *tests]):
            raise Bad(f"{name} must name its files and its tests")
        listed[name] = {"files": files, "tests": tests}
    return listed

def layout_problems(listed):
    found = []
    for path in sorted(ROOT.iterdir()):
        if path.is_symlink():
            found.append(f"{path.name} is a link")
        elif path.name == "__pycache__" and path.is_dir():
            found.extend(tree_problems(path))
        elif path.is_dir() and path.name.startswith("."):
            if path.name == ".github":
                found.extend(tree_problems(path))
            elif path.name != ".git":
                found.append(f"{path.name} is hidden")
        elif path.is_dir() and path.name not in listed:
            found.append(f"{path.name} is a folder that nobody has named")
    for name in listed:
        folder = ROOT / name
        if folder.is_symlink() or not folder.is_dir():
            found.append(f"{name} is gone")
    return found

def tree_problems(folder):
    found = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            found.append(f"{path.relative_to(ROOT)} is a link")
        elif path.name.startswith("."):
            found.append(f"{path.relative_to(ROOT)} is hidden")
    return found

def folder_files(folder):
    names = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink():
            raise Bad(f"{path.name} is a link")
        if path.name == "__pycache__" and path.is_dir():
            hidden = tree_problems(path)
            if hidden:
                raise Bad(hidden[0])
            continue
        if path.name.startswith("."):
            raise Bad(f"{path.name} is hidden")
        if path.is_dir():
            raise Bad(f"{path.name} is a folder that nobody has named")
        names.append(path.name)
    return names

def source_tests(folder):
    names = []
    for path in sorted(folder.glob("test_*.py")):
        tree = ast.parse(path.read_text(), filename=path.name)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                        names.append(f"{path.stem}.{node.name}.{item.name}")
    return names

def ran_tests(folder):
    with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as handle:
        path = Path(handle.name)
    try:
        done = subprocess.run([sys.executable, "-B", "-c", RUNNER, str(path)], cwd=folder, capture_output=True, text=True, check=False)
        if done.returncode:
            raise Bad("its tests do not pass")
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError as error:
            raise Bad("its tests do not pass") from error
    finally:
        path.unlink(missing_ok=True)

def same_names(kind, listed, found):
    listed, found = set(listed), set(found)
    problems = []
    if gone := sorted(listed - found):
        problems.append(f"{kind} gone: {gone}")
    if new := sorted(found - listed):
        problems.append(f"{kind} new: {new}")
    return problems

def parse_strict(text):
    lines = text.splitlines()
    if any("\t" in line for line in lines):
        raise Bad("a form that is not allowed")
    value, index = parse_block(lines, 0, 0)
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index != len(lines) or not isinstance(value, dict):
        raise Bad("a form that is not allowed")
    return value

def empty(line):
    stripped = line.strip()
    return not stripped or stripped.startswith("#")

def indent_of(line):
    return len(line) - len(line.lstrip(" "))

def strip_comment(text):
    cut = text.find(" #")
    return text if cut < 0 else text[:cut].rstrip()

def parse_block(lines, index, indent):
    start = index
    while index < len(lines) and empty(lines[index]):
        index += 1
    if index == len(lines) or indent_of(lines[index]) < indent:
        return {}, index
    if indent_of(lines[index]) > indent:
        raise Bad("a form that is not allowed")
    value, index = parse_list(lines, index, indent) if lines[index].lstrip(" ").startswith("- ") else parse_map(lines, index, indent)
    if index <= start:
        raise Bad("a form that is not allowed")
    return value, index

def parse_map(lines, index, indent):
    mapping = {}
    while index < len(lines):
        if empty(lines[index]):
            index += 1
            continue
        here = indent_of(lines[index])
        if here < indent:
            break
        if here > indent or lines[index].lstrip(" ").startswith("-"):
            raise Bad("a form that is not allowed")
        start = index
        key, value, index = parse_pair(strip_comment(lines[index].lstrip(" ")), lines, index, indent)
        if index <= start or key in mapping:
            raise Bad("a form that is not allowed")
        mapping[key] = value
    return mapping, index

def parse_list(lines, index, indent):
    items = []
    while index < len(lines):
        if empty(lines[index]):
            index += 1
            continue
        here = indent_of(lines[index])
        if here < indent:
            break
        body = strip_comment(lines[index].lstrip(" "))
        if here > indent or not body.startswith("- ") or body.startswith("-  "):
            raise Bad("a form that is not allowed")
        rest = body[2:]
        start = index
        index += 1
        if ":" in rest:
            key, value, index = parse_pair(rest, lines, index - 1, indent + 2)
            item = {key: value}
            nested, index = parse_map(lines, index, indent + 2)
            if set(item) & set(nested):
                raise Bad("a form that is not allowed")
            item.update(nested)
            items.append(item)
        else:
            items.append(parse_scalar(rest))
        if index <= start:
            raise Bad("a form that is not allowed")
    return items, index

def parse_pair(body, lines, index, indent):
    if body.startswith(("'", '"')):
        raise Bad("a name in quotes")
    if body.endswith(":") and ": " not in body:
        key, raw = body[:-1], None
    elif ": " in body:
        key, raw = body.split(": ", 1)
    else:
        raise Bad("a form that is not allowed")
    if not key or not key.replace("-", "").replace("_", "").isalnum() or key[0].isdigit():
        raise Bad("a name in quotes" if any(c in key for c in "\"'") else "a form that is not allowed")
    index += 1
    if raw is None:
        value, index = parse_block(lines, index, indent + 2)
        return key, value, index
    if raw == "|":
        value, index = parse_literal(lines, index, indent)
        return key, value, index
    return key, parse_scalar(raw), index

def parse_scalar(raw):
    if not raw:
        raise Bad("a form that is not allowed")
    if raw[0] in "\"'":
        raise Bad("a name in quotes")
    if raw[0] in "[{":
        raise Bad("a list on one line")
    if raw[0] in "|>&*!":
        raise Bad("a value that is put together")
    return raw

def parse_literal(lines, index, indent):
    collected = []
    block = None
    start = index
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            collected.append("")
            index += 1
            continue
        here = indent_of(line)
        if here <= indent:
            break
        if block is None:
            block = here
        if here < block:
            break
        collected.append(line[block:])
        index += 1
    if index < len(lines) and index == start and lines[index].strip():
        raise Bad("a form that is not allowed")
    return "\n".join(collected), index

def canonical_part(part):
    return bool(part) and part not in {".", ".."} and all(c.isalnum() or c in "._-" for c in part)

def check_uses(node):
    if isinstance(node, dict):
        if "uses" in node:
            value = node["uses"]
            if not isinstance(value, str):
                raise Bad("an action without a full commit")
            if value.startswith("./") or value.startswith("../") or value in {".", ".."}:
                raise Bad("./ is refused")
            name, sep, commit = value.partition("@")
            parts = name.split("/")
            if not sep or len(parts) < 2 or not all(canonical_part(part) for part in parts) or len(commit) != 40 or any(c not in "0123456789abcdef" for c in commit):
                raise Bad("an action without a full commit")
        for child in node.values():
            check_uses(child)
    elif isinstance(node, list):
        for child in node:
            check_uses(child)

def real_action(data):
    runs = data.get("runs")
    if not isinstance(runs, dict) or not isinstance(runs.get("using"), str) or not runs["using"]:
        raise Bad("it is not a real action")

_ACTIONLINT = None

def actionlint_bin():
    global _ACTIONLINT
    if _ACTIONLINT is not None:
        return _ACTIONLINT
    key = (platform.system(), platform.machine())
    if key not in ARCHIVES:
        raise Bad("actionlint is not pinned for this machine")
    kind, digest = ARCHIVES[key]
    url = f"https://github.com/rhysd/actionlint/releases/download/v{ACTIONLINT}/actionlint_{ACTIONLINT}_{kind}.tar.gz"
    with urllib.request.urlopen(url) as response:
        blob = response.read()
    if hashlib.sha256(blob).hexdigest() != digest:
        raise Bad("actionlint does not match its checksum")
    binary = Path(tempfile.mkdtemp(prefix="actionlint-")) / "actionlint"
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
        extracted = archive.extractfile("actionlint")
        if extracted is None:
            raise Bad("actionlint is missing from its archive")
        binary.write_bytes(extracted.read())
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    _ACTIONLINT = binary
    return binary

def workflow_problems():
    github = ROOT / ".github"
    workflows = github / "workflows"
    config = ROOT / CONFIG
    if github.is_symlink() or workflows.is_symlink() or not workflows.is_dir():
        return ["the workflows folder is missing"]
    if config.is_symlink() or not config.is_file():
        return ["the actionlint config is missing or a link"]
    if any((ROOT / path).exists() or (ROOT / path).is_symlink() for path in OTHER_CONFIG):
        return ["another actionlint config is refused"]
    found = []
    files = sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")])
    if not files:
        return ["the workflows folder is missing"]
    for path in files:
        if path.is_symlink() or not path.is_file():
            found.append(f"{path.relative_to(ROOT)} is a link")
            continue
        try:
            check_uses(parse_strict(path.read_text()))
        except Bad as error:
            found.append(str(error))
    try:
        binary = actionlint_bin()
    except (Bad, OSError) as error:
        return [*found, str(error)]
    done = subprocess.run(
        [str(binary), "-config-file", str(config), "-shellcheck=", "-pyflakes=", *[str(path) for path in files]],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    if done.returncode:
        print(done.stdout + done.stderr, file=sys.stderr)
        found.append("a workflow is not right")
    return found

def problems(name, spec):
    folder = ROOT / name
    if folder.is_symlink() or not folder.is_dir():
        return ["a check that was deleted"]
    try:
        files = folder_files(folder)
    except Bad as error:
        return [str(error)]
    found = same_names("a file", spec["files"], files)
    action = folder / "action.yml"
    if "action.yml" not in files or not action.is_file():
        found.append("it has no action.yml")
    else:
        try:
            data = parse_strict(action.read_text())
            real_action(data)
            check_uses(data)
        except Bad as error:
            found.append(str(error))
    try:
        source = source_tests(folder)
    except (SyntaxError, OSError) as error:
        return [*found, f"its tests cannot be read: {error}"]
    found.extend(same_names("a test", spec["tests"], source))
    if not spec["tests"]:
        found.append("it has no tests")
        return found
    try:
        result = ran_tests(folder)
    except Bad as error:
        return [*found, str(error)]
    found.extend(same_names("a test that ran", spec["tests"], result["ran"]))
    if result["skipped"]:
        found.append("a test was left out")
    if result["expectedFailures"] or result["unexpectedSuccesses"]:
        found.append("a test is expected to fail")
    if result["failures"] or result["errors"]:
        found.append("its tests do not pass")
    return found

def main():
    try:
        listed = listed_checks()
    except (Bad, tomllib.TOMLDecodeError) as error:
        print(str(error), file=sys.stderr)
        return True
    other = [*layout_problems(listed), *workflow_problems()]
    wrong = {name: found for name, spec in listed.items() if (found := problems(name, spec))}
    for item in other:
        print(item, file=sys.stderr)
    for name, found in wrong.items():
        print(f"{name}: {'; '.join(found)}", file=sys.stderr)
    print(f"{len(listed)} checks, {len(wrong) + len(other)} with a problem")
    return bool(wrong or other)

if __name__ == "__main__":
    sys.exit(main())
