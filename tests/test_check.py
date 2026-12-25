import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from compiler import compile_source, decode_source  # noqa: E402
from parser import dump_ast  # noqa: E402

ERRORS = ROOT / "tests" / "errors"


def problems(source: str) -> list[tuple]:
    return [(d.stage, d.line, d.column, d.message) for d in compile_source(source).diagnostics]


def cmm(*args: str, stdin: bytes = b"") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, ROOT / "src" / "cli.py", *args], input=stdin, capture_output=True)


class Diagnostics(unittest.TestCase):
    def test_semantic_errors(self):
        self.assertEqual(problems((ERRORS / "types.cmm").read_text("utf-8")), [
            ("semantic", 2, 1, "Cannot assign 'str' to 'x' of type 'int'"),
            ("semantic", 7, 9, "'add' takes 2 argument(s), got 1"),
            ("semantic", 8, 7, "'count' is not defined"),
            ("semantic", 9, 1, "'break' outside a loop"),
        ])

    def test_each_syntax_mistake_is_reported_once(self):
        found = problems((ERRORS / "syntax.cmm").read_text("utf-8"))
        self.assertEqual([(stage, line) for stage, line, _, _ in found], [("syntax", 2), ("syntax", 4), ("lexical", 5)])

    def test_unexpected_indent_alone_is_still_reported(self):
        self.assertEqual([p[:2] for p in problems("x = 1\n    y = 2\n")][:1], [("syntax", 2)])

    def test_underline_covers_the_word(self):
        error = compile_source("print(count)\n").diagnostics[0]
        self.assertEqual((error.column, error.end_column), (7, 12))
        self.assertTrue(error.render("a.cmm", "print(count)\n").endswith("\n    print(count)\n          ^^^^^"))

    def test_windows_line_endings_and_bom(self):
        self.assertEqual(decode_source(b"\xef\xbb\xbfx = 1\r\ny = 2\r\n"), "x = 1\ny = 2\n")


class NewSyntax(unittest.TestCase):
    def test_several_patterns_in_one_case(self):
        source = "n = 2\nmatch n:\n    case 1, 2 => print(1)\n    case _ => print(0)\n"
        self.assertEqual(problems(source), [])
        self.assertEqual(len(compile_source(source).ast.statements[1].cases[0].pattern.options), 2)

    def test_several_loop_variables(self):
        for target in ("(a, b)", "[a, b]", "(a, b,)"):
            source = f"for {target} in [(1, 2)]:\n    print(a, b)\n"
            self.assertEqual(problems(source), [])
            self.assertEqual(compile_source(source).ast.statements[0].target, ("a", "b"))
            self.assertIn("'b'", dump_ast(compile_source(source).ast))

    def test_unclosed_loop_variables(self):
        self.assertEqual(problems("for (a, b in [(1, 2)]:\n    print(a)\n")[0][:2], ("syntax", 1))


class CommandLine(unittest.TestCase):
    def test_exit_codes(self):
        self.assertEqual(cmm("check", "--stdin", "a.cmm", stdin=b"x = 1\n").returncode, 0)
        self.assertEqual(cmm("check", str(ERRORS / "types.cmm")).returncode, 1)
        self.assertEqual(cmm("check", "missing.cmm").returncode, 2)
        self.assertEqual(cmm("check", "--stdin", "a.cmm", stdin=b"\xff\xfe").returncode, 2)

    def test_json(self):
        output = cmm("check", "--json", "--stdin", "a.cmm", stdin="# سلام\nprint(count)\n".encode()).stdout
        self.assertEqual(json.loads(output), {"diagnostics": [
            {"stage": "semantic", "message": "'count' is not defined", "line": 2, "column": 7, "end_column": 12},
        ]})

    def test_showing_passes(self):
        output = cmm("check", "--tokens", "--ast", "--symbols", "--stdin", "a.cmm", stdin=b"x = 1\n").stdout.decode()
        for text in ("--- Tokens ---", "AssignmentStmt(", "Scope: global", "a.cmm: no errors"):
            self.assertIn(text, output)


if __name__ == "__main__":
    unittest.main()
