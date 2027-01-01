"""What is special about C and C++: CodeQL sees only one build, and it does not follow a function that is there twice.

It starts no build, and nothing of the repository runs. It sees what gcc compiles without any -D, and leaves out without a word what
stands behind another #if, #ifdef or #else. And it follows no value through a function that several files have: with two programs in a
repository it finds nothing that comes in through a main. Each of them needs an entry, as the red sentence says it:

    [[hidden]]
    path = "src/clock.c"
    behind = "#ifdef CLOCK_TEST"
    reason = "Only a test sets it."
    waits_until = 2027-01-20

    [[hidden]]
    path = "src/clock.c"  # the first one of them
    behind = "main(), which is there 2 times"  # with one more it is another entry
    reason = "Both are tests, and nobody else starts them."
    waits_until = 2027-01-20

All this is so in the version of CodeQL that code_scan.py names. Whoever takes a new one tries it again.
"""

# This asks the tables of CodeQL, because its library takes 50 seconds more.
QUESTION = """/**
 * @id ours/left-out
 * @kind diagnostic
 */
string path(@fun_decl one) {
  exists(@location_default at, @file file | fun_decls(one, _, _, _, at) and locations_default(at, file, _, _, _, _) and files(file, result))
}

string words(@ppd_branch one) {
  exists(int kind, string word, string head | preprocdirects(one, kind, _) and preproctext(one, head, _) and result = word + " " + head |
    kind = 0 and word = "#if" or kind = 1 and word = "#ifdef" or kind = 2 and word = "#ifndef" or
    kind = 3 and word = "#elif" or kind = 15 and word = "#elifdef" or kind = 16 and word = "#elifndef")
}

predicate left(@element one, string said) {
  said = words(one) and not preproctrue(one)
  or
  exists(@ppd_branch begin, @ppd_branch b | preprocpair(begin, one) and one instanceof @ppd_else and said = "#else of " + words(begin) |
    (b = begin or preprocpair(begin, b)) and not preprocfalse(b))
  or
  exists(@function f, string name, int n | fun_decls(one, f, _, name, _) and fun_def(one) and n > 1 |
    n = strictcount(@location_default at | exists(@fun_decl d | fun_decls(d, f, _, _, at) and fun_def(d))) and
    path(one) = min(@fun_decl d | fun_decls(d, f, _, _, _) and fun_def(d) | path(d)) and
    said = name + "(), which is there " + n.toString() + " times")
}

class Left extends @element {
  Left() { left(this, _) }
  string toString() { left(this, result) }
  predicate hasLocationInfo(string path, int line, int a, int b, int c) {
    exists(@location_default at, @file file | locations_default(at, file, line, a, b, c) and files(file, path) |
      preprocdirects(this, _, at) or fun_decls(this, _, _, _, at))
  }
}
from Left one
select one, one.toString()
"""
