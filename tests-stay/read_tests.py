"""Which tests stand in one file, and what can skip each of them? It only looks at the text. Nothing of the file is started.

It finds a function with an attribute such as #[test] in Rust. Everything that can skip a test is a mark of it, and what counts is its
text: #[ignore], and #[cfg(unix)] of the test or of a mod around it. It does not find a test whose name is put together by a macro.
"""
import re

LANGUAGES = {".rs": "Rust"}

# Every comment and every text of a language. A comment that can have another one inside is only found by its beginning.
HIDDEN = {
    "Rust": r"""//[^\n]*|/\*|\b[bc]?r(#*)".*?"\1|"(?:\\.|[^"\\])*"|'(?:\\[^\n]+?|[^'\\\n])'""",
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


def language_of(path):
    """The language of a file, by the end of its name: "Rust" or None."""
    _, point, end = path.rpartition(".")
    return LANGUAGES.get(point + end)


def tests_in(path, content):
    """A list with a pair for each test in the file: its name, and a frozenset with the text of each of its marks. content is bytes.

    The same name can stand there twice. A file that cannot be read is a ValueError.
    """
    language = language_of(path)
    text = content.decode()
    code = blanked(text, language)
    found, pieces = {"Rust": rust}[language](code, pairs_in(code), text)
    return [(name, frozenset(marks).union(mark for begin, end, mark in pieces if begin < place < end)) for name, place, marks in found]


def blanked(text, language):
    """The same text with blanks in place of every comment and of the inside of every text. So each place stays where it is."""
    parts, at = [], 0
    while found := HIDDEN[language].search(text, at):
        begin, end = found.span()
        if found[0] == "/*":
            end = comment_end(text, end)
        blank = re.sub(r"[^\n]", " ", text[begin:end])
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
