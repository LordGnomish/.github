"""Which tests stand in one file, and what can skip each of them? It only looks at the text. Nothing of the file is started.

It finds a method of a class in Python, and a function in a file of pytest; a function with an attribute such as #[test] in Rust; a call of
test or it in JavaScript and in TypeScript; and a function for XCTest or with @Test in Swift. Everything that can skip a test is a mark of
it, and what counts is its text: @unittest.skip('why'), pytest.skip('why'), #[ignore], #[cfg(unix)] of the test or of a mod around it,
describe.skip, .disabled("why"), and in Swift also the line with #if.

It does not find a test that a macro makes, and one whose name is put together while it runs. It does not see an if around a test in
JavaScript, XCTSkip in setUp in Swift, and a skip in another function that a test calls. When a skip stands behind an if, the skip is the
mark, and the text of the if does not count.
"""
import ast
import re

LANGUAGES = {".py": "Python", ".rs": "Rust", ".swift": "Swift"}
LANGUAGES |= dict.fromkeys((".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"), "JavaScript")
FUNCTIONS = ast.FunctionDef, ast.AsyncFunctionDef
MARKS = {"skip", "skipIf", "skipUnless", "expectedFailure", "skipif", "xfail"}  # the last two are those of pytest

# A regular expression. Its / stands at the beginning of a line, behind return, or behind one of these signs.
REGULAR = r"(?:^|(?<=[(,=:\[!&|?{};+*%<>~^])|(?<=\breturn))[ \t]*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/"
# Every comment and every text of a language. A comment that can have another one inside is only found by its beginning.
HIDDEN = {
    "Rust": r"""//[^\n]*|/\*|\b[bc]?r(#*)".*?"\1|"(?:\\.|[^"\\])*"|'(?:\\[^\n]+?|[^'\\\n])'""",
    "Swift": r'''//[^\n]*|/\*|(#*)""".*?"""\1|(#+)".*?"\2|"(?:\\.|[^"\\\n])*"''',
    "JavaScript": rf"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|{REGULAR}""",
}
HIDDEN = {language: re.compile(pattern, re.DOTALL | re.MULTILINE) for language, pattern in HIDDEN.items()}

# What stands between two brackets. There can be more brackets in it, up to five deep.
INSIDE = r"[^()\[\]]*+"
for _ in range(5):
    INSIDE = rf"(?:[^()\[\]]++|[(\[]{INSIDE}[)\]])*+"
# In Rust and in Swift: all attributes, then words such as pub(crate) and async, and then what it is, and its name.
DECLARED = re.compile(
    rf"((?:(?:#\s*\[{INSIDE}\]|@[\w.]++(?:\({INSIDE}\))?)\s*+)++)(?:\w++\s*+(?:\({INSIDE}\)\s*+)?)*?"
    r"\b(fn|mod|func|struct|class(?!\s+func\b)|actor|enum)\s+(\w+|`[^`\n]*`)"
)
# In Rust: one attribute, of the test or of the whole file, and the condition that is no mark, because every test has it.
ATTRIBUTE = re.compile(rf"#\s*(!?)\s*\[\s*({INSIDE})\]")
CONDITION = re.compile(r"cfg\s*\((?!\s*test\s*\))")
# In Swift: what an attribute says about a skip, and XCTSkip, XCTSkipIf and XCTSkipUnless.
TRAIT = re.compile(rf"\.\s*(?:disabled|enabled)\b(?:\s*\({INSIDE}\))?")
XCTSKIP = re.compile(rf"\bXCTSkip\w*(?:\s*\({INSIDE}\))?")
# In JavaScript: one of the four words, with what stands behind it, such as .skip. Then a name, and the beginning of an object behind it.
CALL = re.compile(r"(?<![\w$.])(test|it|describe|suite)((?:\s*\.\s*[\w$]+)*)\s*\(")
NAME = re.compile(r"\s*(['\"`])(\s*)\1(?:\s*,\s*(\{))?")
# In such an object: skip or todo with its value. Anywhere in the call: something like t.skip('why').
OPTION = re.compile(rf"\b(?:skip|todo)\b(?:[^()\[\]{{}},]++|[(\[]{INSIDE}[)\]])*+")
CALLED = re.compile(rf"(?:(?<![\w$])[\w$]++\s*+)?\.\s*(?:skip|todo)\s*(?=\()(?:\({INSIDE}\))?")


def language_of(path):
    """The language of a file, by the end of its name: "Python", "Rust", "JavaScript", "Swift" or None."""
    _, point, end = path.rpartition(".")
    return LANGUAGES.get(point + end)


def tests_in(path, content):
    """A list with a pair for each test in the file: its name, and a frozenset with the text of each of its marks. content is bytes.

    The same name can stand there twice. A file that cannot be read is a ValueError.
    """
    language = language_of(path)
    if language == "Python":
        return python(path, content)
    text = content.decode()
    code = blanked(text, language)
    found, pieces = {"Rust": rust, "JavaScript": javascript, "Swift": swift}[language](code, pairs_in(code), text)
    return [(name, frozenset(marks).union(mark for begin, end, mark in pieces if begin < place < end)) for name, place, marks in found]


def last_word(node):
    """The word skip for unittest.skip, and also for unittest.skip("why")."""
    node = node.func if isinstance(node, ast.Call) else node
    return getattr(node, "attr", getattr(node, "id", ""))


def marks_before(nodes, known):
    """The text of each of these decorators that is a mark. One that has got a name at the top of the file counts as what stands there."""
    found = [known.get(getattr(node, "id", None), node) for node in nodes]
    return {f"@{ast.unparse(node)}" for node in found if last_word(node) in MARKS}


def marks_inside(nodes, outside=False):
    """The text of each skipTest, SkipTest, pytest.skip and the like in them. With outside it does not look into a class or a function."""
    found, waiting = set(), list(nodes)
    while waiting:
        node = waiting.pop()
        of_pytest = last_word(getattr(getattr(node, "func", node), "value", None)) == "pytest"
        if last_word(node) in ("skipTest", "SkipTest") or of_pytest and last_word(node) in ("skip", "xfail", "importorskip"):
            found.add(ast.unparse(node))
        elif not outside or not isinstance(node, (ast.ClassDef, ast.Lambda, *FUNCTIONS)):
            waiting += ast.iter_child_nodes(node)
    return found


def python(path, content):
    try:
        tree = ast.parse(content, path)
    except SyntaxError as error:
        raise ValueError(str(error)) from error
    known = {one.targets[0].id: one.value for one in tree.body if isinstance(one, ast.Assign) and isinstance(one.targets[0], ast.Name)}
    of_all = known.get("pytestmark")
    whole = marks_before(getattr(of_all, "elts", [of_all]), known) | marks_inside(tree.body, outside=True)
    whole |= marks_inside(one for one in tree.body if getattr(one, "name", "") == "setUpModule")
    found = []
    for group in tree.body:
        if isinstance(group, ast.ClassDef) and group.bases:
            methods = [one for one in group.body if isinstance(one, FUNCTIONS)]
            marks = marks_before(group.decorator_list, known) | marks_inside(one for one in methods if one.name in ("setUp", "setUpClass"))
            found += [(f"{group.name}.{one.name}", one, whole | marks) for one in methods if one.name.startswith("test")]
        elif isinstance(group, FUNCTIONS) and group.name.startswith("test_") and re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", path):
            found.append((group.name, group, whole))
    return [(name, frozenset(marks | marks_before(one.decorator_list, known) | marks_inside([one]))) for name, one, marks in found]


def blanked(text, language):
    """The same text with blanks in place of every comment and of the inside of every text. So each place stays where it is."""
    parts, at = [], 0
    while found := HIDDEN[language].search(text, at):
        begin, end = found.span()
        if found[0] == "/*":
            end = comment_end(text, end)
        blank = re.sub(r"[^\n]", " ", text[begin:end])
        if language == "JavaScript" and found[0][0] in "'\"`":  # the signs around a name are needed to find it
            blank = found[0][0] + blank[1:-1] + found[0][0]
        parts += [text[at:begin], blank]
        at = end
    return "".join([*parts, text[at:]])


def comment_end(text, at):
    """Behind the end of a comment that can have other ones inside."""
    deep = 1
    for sign in re.compile(r"/\*|\*/").finditer(text, at):
        deep += 1 if sign[0] == "/*" else -1
        if not deep:
            return sign.end()
    return len(text)


def pairs_in(code):
    """The place of each bracket that opens, with the place of the one that closes it."""
    waiting, pairs = [], {}
    for sign in re.finditer(r"[(\[{}\])]", code):
        if sign[0] in "([{":
            waiting.append(sign)
        elif waiting and waiting[-1][0] + sign[0] in ("()", "[]", "{}"):
            pairs[waiting.pop().start()] = sign.start()
    return pairs


def block(code, pairs, at):
    """Where the next { stands, and the } that closes it."""
    begin = code.find("{", at)
    return begin, pairs.get(begin, len(code))


def one_line(text):
    """The text of a mark. It stays the same one when somebody only breaks its lines in another way."""
    return re.sub(r",? ?(?=[)\]])|(?<=[(\[]) ", "", " ".join(text.split()))


def marks_in(pattern, code, text, begin, end):
    """The text of everything that the pattern finds in a piece of the code."""
    return {one_line(text[one.start():one.end()]) for one in pattern.finditer(code, begin, end)}


def rust(code, pairs, text):
    """The tests as name, place and marks. Then each piece of the file with a mark that all tests in it have, as begin, end and mark."""
    def mark(attribute):  # one for the whole file looks like one for a mod, so a test can move from one to the other
        return f"#[{one_line(text[attribute.start(2):attribute.end(2)])}]"

    found, pieces = [], [(-1, len(code), mark(one)) for one in ATTRIBUTE.finditer(code) if one[1] and CONDITION.match(one[2])]
    for one in DECLARED.finditer(code):
        attributes = list(ATTRIBUTE.finditer(code, *one.span(1)))
        marks = {mark(each) for each in attributes if CONDITION.match(each[2]) or re.search(r"\bignore\b", each[2])}
        if one[2] == "fn" and any(re.match(r"[\w:]*", each[2])[0].endswith("test") for each in attributes):
            found.append((one[3], one.start(), marks))
        elif marks and re.compile(r"\s*\{").match(code, one.end()):  # a mod can also stand in a file of its own
            pieces += [(*block(code, pairs, one.end()), mark) for mark in marks]
    return found, pieces


def conditions(code):
    """In Swift each piece behind #if, #elseif or #else. Its mark has all these lines that lead to it."""
    waiting, pieces = [], []
    for one in re.finditer(r"^[ \t]*#(if|elseif|else|endif)\b.*", code, re.MULTILINE):
        said = ""
        if one[1] != "if" and waiting:
            begin, said = waiting.pop()
            pieces.append((begin, one.start(), said))
        if one[1] != "endif":
            waiting.append((one.end(), one_line(f"{said} {one[0]}")))
    return pieces


def swift(code, pairs, text):
    """The same as rust. When a file has both imports, a function counts once."""
    found, pieces = {}, conditions(code)
    has_testing, has_xctest = (re.search(rf"\bimport\s+{name}\b", code) for name in ("Testing", "XCTest"))
    for one in DECLARED.finditer(code):
        marks = marks_in(TRAIT, code, text, *one.span(1))
        if one[2] == "func" and has_testing and re.search(r"@Test\b", one[1]):
            found[one.start(3)] = one[3].strip("`"), marks
        elif marks:
            pieces += [(*block(code, pairs, one.end()), mark) for mark in marks]
    for one in re.finditer(r"\bfunc\s+(test\w*)\(", code) if has_xctest else ():
        found.setdefault(one.start(1), (one[1], set()))
    for place, (name, marks) in found.items():
        body = block(code, pairs, pairs.get(code.find("(", place), place))
        found[place] = name, place, marks | marks_in(XCTSKIP, code, text, *body)
    return found.values(), pieces


def javascript(code, pairs, text):
    """The same as rust. A name comes out of the text as it was."""
    found, pieces, only = [], [], set()
    for one in CALL.finditer(code):
        said, end = re.sub(r"\s", "", one[1] + one[2]), pairs.get(one.end() - 1, len(code))
        words, name = said.split("."), NAME.match(code, one.end())
        marks = marks_in(OPTION, code, text, name.start(3), pairs.get(name.start(3), end)) if name and name[3] else set()
        marks |= {said} if {"skip", "todo"} & {*words} else set()
        only |= {said} if "only" in words else set()
        if one[1] in ("describe", "suite"):
            pieces += [(one.start(), end, mark) for mark in marks]
        elif name and not (name[1] == "`" and "${" in text[name.start(2):name.end(2)]):
            marks |= marks_in(CALLED, code, text, name.end(), end)
            found.append((text[name.start(2):name.end(2)], one.start(), marks, "only" in words))
    return [(name, place, marks if is_only else marks | only) for name, place, marks, is_only in found], pieces
