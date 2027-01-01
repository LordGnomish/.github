"""Tests for cpp.py, and for what CodeQL says about its question: the code in C that it leaves out."""
from played import LIST
from played import Played
from played import days
from played import entry

RED, C = "RED: a.c:{} CodeQL leaves out what stands behind {}", "cpp: 1 files, 0 findings, 0 seconds"
TWICE, MORE = (f"main(), which is there {number} times" for number in (2, 3))


class WhatIsLeftOut(Played):
    def test_each_of_them_is_red_once_in_each_file(self):
        self.commit({"a.c": "", "b.c": ""})
        left = [["b.c", 9, TWICE], ["a.c", 7, "#ifdef X"], ["a.c", 3, "#ifdef X"], ["a.c", 30, "#ifdef X"], ["a.c", 5, "#if Y  >\n 1"]]
        red = [RED.format(5, "#if Y > 1"), RED.format(3, "#ifdef X"), RED.format(9, TWICE).replace("a.c", "b.c")]
        self.assertEqual(self.start({"left": left}), [*red, "cpp: 2 files, 0 findings, 0 seconds"])

    def test_an_entry_is_for_one_file_and_for_exactly_these_words(self):
        self.commit({"a.c": "", LIST: entry("hidden", "a.c", TWICE)})
        name = f"{LIST}: the entry for a.c {TWICE}"
        self.assertEqual(self.start({"left": [["a.c", 4, TWICE]]}), [f"{name} is used: It has to be.", C])
        self.assertEqual(self.start({"left": [["a.c", 4, MORE]]}), [RED.format(4, MORE), f"{name} waits until {days(10)}", C])

    def test_the_question_goes_only_to_c_and_to_rust(self):
        self.commit({"a.c": "", "b.js": "", "c.py": "", "d.rs": ""})
        self.start()
        asked = {one["language"]: len([word for word in one["words"] if word.endswith(".ql")]) for one in self.asked()}
        self.assertEqual(asked, {"cpp": 1, "javascript": 0, "python": 0, "rust": 1})
