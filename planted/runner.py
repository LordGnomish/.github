"""Runs one test by its name, and writes how it has ended into the pipe that is its output. planted.py starts this text with -c.

The answer is passed, failed (an assertion), skipped, the name of another exception, no test or 2 tests. When more than one of these
is true, all of them stand there. It only counts when this program ends with 0, so a test that takes it down has no answer.
"""
import os
import sys
import unittest

answer = os.dup(1)  # no program that the test starts gets this one
for output in 1, 2:  # what the test itself says goes nowhere
    os.dup2(os.open(os.devnull, os.O_WRONLY), output)
ends = set()


class Result(unittest.TestResult):
    def addSuccess(self, test):
        ends.add("passed")

    def addSkip(self, test, reason):
        ends.add("skipped")

    def addFailure(self, test, error):
        ends.add("failed")

    def addError(self, test, error):
        ends.add(error[0].__name__)

    def addSubTest(self, test, part, error):
        if error:
            ends.add("failed" if issubclass(error[0], test.failureException) else error[0].__name__)


result, loader, count = Result(), unittest.defaultTestLoader, 0
sys.path.insert(0, os.getcwd())
try:
    tests = loader.loadTestsFromName(sys.argv[1])
    count = 0 if loader.errors else tests.countTestCases()
    if count == 1:
        tests.run(result)
except BaseException as error:  # whatever it is, it has a name
    ends.add(type(error).__name__)
if count == 1:
    count = result.testsRun  # its class can keep a test away, and it can run it twice
if count != 1:
    ends = {f"{count} tests" if count else "no test"}
os.write(answer, " and ".join(sorted(ends)).encode())
os._exit(0)  # what the test has left running does not hold this up
