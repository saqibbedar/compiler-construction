# Builds and runs real programs with the C++ compiler of this computer

import math
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).parent.parent
TESTS = ROOT / "tests"

# tests/runtime_errors/all.cmm reads a number and runs the mistake with that number
RUNTIME_ERRORS = [
    (10, 'division by zero'),
    (12, 'division by zero'),
    (14, 'division by zero'),
    (16, 'division by zero'),
    (18, 'division by zero'),
    (20, "too large for 'int'"),
    (22, "too large for 'int'"),
    (24, "too large for 'int'"),
    (26, "too large for 'int'"),
    (28, "too large for 'int'"),
    (30, "too large for 'int'"),
    (32, 'negative power'),
    (34, 'fractional power'),
    (36, 'cannot convert "abc" to int'),
    (38, 'cannot convert "" to int'),
    (40, "too large for 'int'"),
    (42, 'cannot convert "1.5x" to float'),
    (44, 'cannot convert 1e+30 to int'),
    (3, 'too much recursion'),
    (48, 'step of a range'),
    (51, 'no more input'),
    (53, 'there is no [2] in a list of 2 items'),
    (55, 'there is no [-2] in a list of 1 item'),
    (58, 'there is no [0] in a list of 0 items'),
    (60, 'there is no [3] in a text of 3 characters'),
    (62, "this dict has no key 'b'"),
    (65, "this dict has no key 'a'"),
    (68, 'cannot pop from an empty list'),
    (70, 'there is no [5]'),
    (72, 'step of a slice'),
    (74, 'too long'),
    (77, 'keys were added to this dict'),
    (7, 'has no value yet'),
]


def cmm(*args, stdin: str = "") -> subprocess.CompletedProcess:
    command = [sys.executable, ROOT / "src" / "cli.py", *args]
    return subprocess.run(command, input=stdin.encode(), capture_output=True, timeout=120)


def text(data: bytes) -> str:
    return data.decode("utf-8").replace("\r\n", "\n")


def python_value(op: str, a, b):
    """What C-- should print for 'a op b', worked out by Python; None if C-- reports an error."""
    try:
        result = {
            "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b, "/": lambda: a / b, "//": lambda: a // b,
            "%": lambda: a % b, "**": lambda: a**b, "<": lambda: a < b, "==": lambda: a == b, ">=": lambda: a >= b,
        }[op]()
    except (ZeroDivisionError, OverflowError):
        return None
    if isinstance(result, bool):
        return str(result).lower()
    if isinstance(result, int) and not -(2**63) <= result < 2**63:
        return None
    if isinstance(result, complex) or (isinstance(a, int) and isinstance(b, int) and op == "**" and b < 0):
        return None
    return None if isinstance(result, float) and not math.isfinite(result) else str(result)


class Temporary(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cmm test "))  # a space, as in many real paths
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def write(self, source: str, name: str = "app.cmm") -> Path:
        path = self.folder / name
        path.write_text(source, "utf-8")
        return path


class Programs(unittest.TestCase):
    def test_programs_print_what_they_should(self):
        programs = sorted((TESTS / "run").glob("*.cmm"))
        with ThreadPoolExecutor(4) as pool:
            for path, result in zip(programs, pool.map(lambda p: cmm("run", p), programs)):
                with self.subTest(path.name):
                    self.assertEqual(text(result.stderr), "")
                    self.assertEqual(text(result.stdout), path.with_suffix(".out").read_text("utf-8"))
                    self.assertEqual(result.returncode, 0)

    def test_runtime_errors(self):
        program = TESTS / "runtime_errors" / "all.cmm"
        self.assertEqual(cmm("build", program).returncode, 0)
        with ThreadPoolExecutor(4) as pool:
            results = pool.map(lambda n: cmm("run", program, stdin=f"{n}\n"), range(len(RUNTIME_ERRORS)))
            for (line, message), result in zip(RUNTIME_ERRORS, results):
                with self.subTest(message, line=line):
                    self.assertEqual(result.returncode, 1)
                    self.assertTrue(text(result.stdout).startswith("start\n"))
                    self.assertTrue(text(result.stderr).startswith(f"[Runtime Error] Line {line}: "), result.stderr)
                    self.assertIn(message, text(result.stderr))


class SameAsPython(Temporary):
    def test_arithmetic(self):
        random.seed(7)
        numbers = [0, 1, -1, 2, -2, 3, 7, -7, 10, 63, 2**31, -(2**31), 2**62, 2**63 - 1, 0.0, 0.5, -0.5, 1.5, -2.5, 0.1, 3.0, 1000000.25]
        numbers += [random.randint(-(10**6), 10**6) for _ in range(6)] + [round(random.uniform(-99, 99), 3) for _ in range(6)]
        lines, expected = [], []
        for a in numbers:
            for b in numbers:
                for op in ("+", "-", "*", "/", "//", "%", "**", "<", "==", ">="):
                    mixed = isinstance(a, int) != isinstance(b, int)
                    if op in ("<", "==", ">=") and mixed and max(abs(a), abs(b)) > 2**53:
                        continue  # C-- compares as float, Python exactly
                    if op == "**" and abs(b) > 100:
                        continue
                    value = python_value(op, a, b)
                    if value is not None:
                        lines.append(f"    print(({a}) {op} ({b}))")
                        expected.append((lines[-1], value))
        random.shuffle(expected)
        expected = expected[:1500]
        source = ""
        for start in range(0, len(expected), 50):
            source += f"fn part{start}():\n" + "\n".join(line for line, _ in expected[start : start + 50]) + f"\npart{start}()\n"
        result = cmm("run", self.write(source))
        self.assertEqual(text(result.stderr), "")
        for (line, wanted), got in zip(expected, text(result.stdout).splitlines(), strict=True):
            self.assertEqual(got, wanted, line)


    def test_slices_and_text(self):
        bounds = [None, 0, 1, 2, 5, 9, -1, -2, -5, -9, 2**63 - 1]
        steps = [None, 1, 2, 7, -1, -2, 2**62, -(2**62)]
        cases = [(a, b, c) for a in bounds for b in bounds for c in steps]
        source, expected = 'xs = [10, 20, 30, 40, 50]\ns = "aé😀d\'"\ne: list[int] = []\n', []
        for number, (a, b, c) in enumerate(cases):
            if number % 250 == 0:
                source += f"fn part{number}():\n"
            part = ":".join("" if bound is None else str(bound) for bound in (a, b, c))
            source += f"    print(xs[{part}], s[{part}], [s[{part}]], e[{part}])\n"
            cut = slice(a, b, c)
            text_part = "aé😀d'"[cut]
            expected.append(f"{[10, 20, 30, 40, 50][cut]} {text_part} {[text_part]} []")
        source += "\n".join(f"part{number}()" for number in range(0, len(cases), 250)) + "\n"
        result = cmm("run", self.write(source))
        self.assertEqual(text(result.stderr), "")
        for case, wanted, got in zip(cases, expected, text(result.stdout).splitlines(), strict=True):
            self.assertEqual(got, wanted, case)


class InputAndCache(Temporary):
    def test_input(self):
        path = self.write('name = input("Name? ")\nage = int(input())\nprint(`{name} {age + 1}`)\n')
        self.assertEqual(text(cmm("run", path, stdin="علی\r\n 20 \n").stdout), "Name? علی 21\n")

    def test_cache(self):
        path = self.write("print(1)\n")
        cache = self.folder / "__cmmcache__"
        self.assertEqual(text(cmm("run", path).stdout), "1\n")
        (exe,) = [f for f in cache.iterdir() if f.suffix != ".cpp"]
        built = exe.stat().st_mtime_ns

        self.assertEqual(text(cmm("run", path).stdout), "1\n")
        self.assertEqual(exe.stat().st_mtime_ns, built, "an unchanged program was built again")

        self.write("print(2)\n")
        self.assertEqual(text(cmm("run", path).stdout), "2\n")
        self.assertFalse(exe.exists(), "the old build was kept")
        self.assertEqual(len(list(cache.iterdir())), 2)

    def test_pause_keeps_the_result_visible(self):
        result = cmm("run", "--pause", self.write("print(count)\n"), stdin="\n")
        self.assertIn("[Finished with exit code 1. Press Enter to close]", text(result.stdout))
        self.assertEqual(result.returncode, 0)

    def test_programs_with_errors_are_not_built(self):
        path = self.write("print(count)\n")
        for command in ("run", "build", "emit"):
            result = cmm(command, path)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn("'count' is not defined", text(result.stderr))
        self.assertFalse((self.folder / "__cmmcache__").exists())


if __name__ == "__main__":
    unittest.main()
