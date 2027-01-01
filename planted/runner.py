"""Run exactly one requested unittest.TestCase and write one strict JSON witness to the saved result descriptor.

Only a genuine assertion failure recorded in that test's body, or a narrow exception from that body, is a conclusive mutation
outcome. Loading, fixtures, cleanup, skips and runner failures remain distinguishable and inconclusive. Other test output is kept
away from the result descriptor. planted.py supplies this source with -c.
"""
import json
import os
import subprocess
import sys
import unittest

answer = os.dup(1)


def close_child_answer():
    """The witness is owned by the original runner, never by a forked test child."""
    global answer
    inherited, answer = answer, None
    if inherited is not None:
        os.close(inherited)


os.register_at_fork(after_in_child=close_child_answer)
for output in 1, 2:
    os.dup2(os.open(os.devnull, os.O_WRONLY), output)
sys.path.insert(0, os.getcwd())


def dotted(name):
    parts = name.split(".")
    return len(parts) > 1 and all(part.isidentifier() for part in parts)


def type_name(kind):
    return f"{kind.__module__}.{kind.__qualname__}"


def flatten(item, cases):
    """Flatten normal unittest suites only; custom suites and error holders are not test cases."""
    if type(item) is unittest.TestSuite:
        for part in item:
            flatten(part, cases)
    elif isinstance(item, unittest.TestCase):
        cases.append(item)
    else:
        raise ValueError("not a normal test suite")


def holder_phase(identity, old):
    phases = {
        "setUpClass": "class_setup", "setUpModule": "module_setup", "tearDownClass": "class_teardown",
        "tearDownModule": "module_teardown",
    }
    for prefix, phase in phases.items():
        if identity.startswith(prefix + " "):
            return phase
    return old


def forbidden(kind):
    """Generic termination, timeout, assertion and operational exceptions never have semantic meaning here."""
    if kind in (Exception, BaseException, RuntimeError):
        return True
    if not issubclass(kind, Exception):
        return True
    generic = (
        AssertionError, TimeoutError, subprocess.SubprocessError, MemoryError, ImportError, SyntaxError, OSError,
        SystemError, RecursionError, EOFError, StopIteration, StopAsyncIteration, unittest.SkipTest,
    )
    return issubclass(kind, generic)


class Watch(unittest.TestResult):
    def __init__(self, requested):
        super().__init__()
        self.requested = requested
        self.phase = "validation"
        self.bad = False
        self.events = []
        self.report = {
            "version": 1,
            "requested": requested,
            "loaded": None,
            "loaded_count": 0,
            "started": [],
            "stopped": [],
            "tests_run": 0,
            "phase": "validation",
            "outcome": "inconclusive",
            "exception_type": None,
            "exception_message": None,
        }

    def startTest(self, test):
        super().startTest(test)
        self.report["started"].append(test.id())
        self.phase = "instance_setup"

    def stopTest(self, test):
        self.report["stopped"].append(test.id())
        super().stopTest(test)
        self.phase = "finished"

    def set_error(self, error):
        self.report["exception_type"] = type_name(error[0])
        try:
            self.report["exception_message"] = str(error[1])
        except BaseException:
            self.report["exception_message"] = None
            self.bad = True

    def remember(self, kind, error, test=None, phase=None):
        phase = self.phase if phase is None else phase
        if test is not None:
            phase = holder_phase(test.id(), phase)
        self.events.append((kind, phase, error[0]))
        self.report["phase"] = phase
        self.set_error(error)

    def addSuccess(self, test):
        self.events.append(("success", self.phase, None))

    def addSkip(self, test, reason):
        self.bad = True
        self.report["phase"] = self.phase

    def addExpectedFailure(self, test, error):
        self.bad = True
        self.remember("error", error, test=test)

    def addUnexpectedSuccess(self, test):
        self.bad = True
        self.report["phase"] = self.phase

    def addFailure(self, test, error):
        self.remember("failure", error, test=test)

    def addError(self, test, error):
        self.remember("error", error, test=test)

    def addSubTest(self, test, part, error):
        if error is None:
            return
        try:
            failure = issubclass(error[0], test.failureException)
        except BaseException:
            failure = False
            self.bad = True
        self.remember("failure" if failure else "error", error, test=test)

    def crash(self, phase, error):
        self.bad = True
        self.remember("error", error, phase=phase)


def phase_call(watch, bound, phase):
    def call(*args, **kwargs):
        watch.phase = phase
        return bound(*args, **kwargs)
    return call


def instrument(test, watch):
    """These wrappers also surround IsolatedAsyncioTestCase's async setup, body and teardown implementations."""
    test._callSetUp = phase_call(watch, test._callSetUp, "instance_setup")
    test._callTestMethod = phase_call(watch, test._callTestMethod, "body")
    test._callTearDown = phase_call(watch, test._callTearDown, "teardown")
    original = test.doCleanups

    def cleanups():
        watch.phase = "cleanup"
        try:
            outcome = original()
        except BaseException:
            watch.phase = "cleanup"
            raise
        watch.phase = "finished"
        return outcome

    test.doCleanups = cleanups


def load_and_run(watch):
    requested = watch.requested
    if not dotted(requested):
        return
    watch.phase = "loading"
    watch.report["phase"] = "loading"
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromName(requested)
    cases = []
    flatten(suite, cases)
    watch.report["loaded_count"] = len(cases)
    if loader.errors:
        watch.bad = True
    if len(cases) != 1 or watch.bad:
        return
    test = cases[0]
    watch.report["loaded"] = test.id()
    if watch.report["loaded"] != requested:
        watch.bad = True
        return
    instrument(test, watch)
    watch.phase = "class_setup"
    if type(suite) is unittest.TestSuite:
        suite.run(watch)
    else:
        unittest.TestSuite([test]).run(watch)


def finish(watch):
    report = watch.report
    report["tests_run"] = watch.testsRun
    requested = watch.requested
    exact = (
        report["loaded"] == requested and report["loaded_count"] == 1 and report["started"] == [requested]
        and report["stopped"] == [requested] and watch.testsRun == 1
    )
    if watch.bad or not exact or len(watch.events) != 1 or watch.phase != "finished":
        if report["phase"] in ("validation", "loading") and report["loaded"] == requested:
            report["phase"] = watch.phase
        return report
    kind, phase, error_type = watch.events[0]
    if kind == "success" and phase == "finished":
        report["phase"] = "finished"
        report["outcome"] = "passed"
        return report
    if phase != "body":
        return report
    assertion = error_type is AssertionError or error_type is unittest.TestCase.failureException
    if kind == "failure" and assertion:
        report["outcome"] = "failed"
    elif kind in ("failure", "error") and not forbidden(error_type):
        report["outcome"] = "exception"
    report["phase"] = "body"
    return report


def main():
    requested = sys.argv[1] if len(sys.argv) > 1 else ""
    watch = Watch(requested)
    try:
        if len(sys.argv) != 2:
            watch.bad = True
        else:
            load_and_run(watch)
    except BaseException:
        phase = "runner" if watch.phase == "finished" else watch.phase
        watch.crash(phase, sys.exc_info())
    return finish(watch)


def emit(report):
    """A short write is not a report; only a completely written frame gets exit status zero."""
    if answer is None:
        os._exit(1)
    try:
        text = json.dumps(report, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n"
        data = memoryview(text.encode("utf-8"))
        while data:
            count = os.write(answer, data)
            if count <= 0:
                raise OSError("partial report")
            data = data[count:]
    except BaseException:
        os._exit(1)
    os._exit(0)


emit(main())
