# Command line for the C-- language: cmm <command> <file>

import argparse
import json
import subprocess
import sys
from pathlib import Path

from codegen import generate
from compiler import Compilation, compile_source, decode_source
from parser import dump_ast
from toolchain import ToolchainError, build

OK, HAS_ERRORS, BAD_USAGE = 0, 1, 2


def build_parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="cmm", description="The C-- language")
    commands = cli.add_subparsers(dest="command", required=True)

    check = commands.add_parser("check", help="report errors without running the program")
    check.add_argument("file", help="the .cmm file")
    check.add_argument("--stdin", action="store_true", help="read the code from stdin; FILE is only its name")
    check.add_argument("--json", action="store_true", help="print errors as JSON, for editors")
    check.add_argument("--tokens", action="store_true", help="also print the tokens")
    check.add_argument("--ast", action="store_true", help="also print the syntax tree")
    check.add_argument("--symbols", action="store_true", help="also print the symbol table")
    check.set_defaults(action=check_command)

    for name, action, text in (
        ("run", run_command, "build the program if needed, then run it"),
        ("build", build_command, "build the program without running it"),
        ("emit", emit_command, "print the generated C++"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("file", help="the .cmm file")
        command.set_defaults(action=action, stdin=False)
        if name == "run":
            command.add_argument("--pause", action="store_true", help="wait for Enter at the end, for editors")
    return cli


def read_source(args) -> str | None:
    try:
        data = sys.stdin.buffer.read() if args.stdin else Path(args.file).read_bytes()
        return decode_source(data)
    except OSError as error:
        print(f"cmm: cannot read {args.file}: {error.strerror}", file=sys.stderr)
    except UnicodeDecodeError:
        print(f"cmm: {args.file} is not a UTF-8 text file", file=sys.stderr)
    return None


def check_command(args) -> int:
    if args.json and (args.tokens or args.ast or args.symbols):
        print("cmm: --json cannot be combined with --tokens, --ast or --symbols", file=sys.stderr)
        return BAD_USAGE
    source = read_source(args)
    if source is None:
        return BAD_USAGE

    result = compile_source(source)
    if args.json:
        print(json.dumps({"diagnostics": [d.to_dict() for d in result.diagnostics]}))
        return HAS_ERRORS if result.diagnostics else OK

    if args.tokens:
        print("--- Tokens ---", *result.tokens, "", sep="\n")
    if args.ast:
        print("--- Syntax Tree ---", dump_ast(result.ast), "", sep="\n")
    if args.symbols:
        print("--- Symbol Table ---")
        print(result.analyzer.symbol_table() if result.analyzer else "Not available: fix the errors below first")
        print()

    for diagnostic in result.diagnostics:
        print(diagnostic.render(args.file, source))
    count = len(result.diagnostics)
    print(f"{args.file}: {count} error{'' if count == 1 else 's'}" if count else f"{args.file}: no errors")
    return HAS_ERRORS if count else OK


def to_cpp(args, result: Compilation) -> str | None:
    """The C++ for a program, or None after printing why there is none."""
    if not result.diagnostics:
        return generate(result.ast, result.analyzer, result.source)
    for problem in result.diagnostics:
        print(problem.render(args.file, result.source), file=sys.stderr)
    return None


def build_program(args) -> tuple[Path | None, int]:
    """Returns the program, or None and an exit code."""
    source = read_source(args)
    if source is None:
        return None, BAD_USAGE

    class Rejected(Exception):
        pass

    def generate_cpp() -> str:
        code = to_cpp(args, compile_source(source))
        if code is None:
            raise Rejected
        return code

    try:
        return build(Path(args.file), source, generate_cpp), OK
    except Rejected:
        return None, HAS_ERRORS


def run_command(args) -> int:
    code = run_program(args)
    if not args.pause:
        return code
    # the terminal closes with this command, so keep the output readable; its exit code no longer matters
    try:
        input(f"\n[Finished{f' with exit code {code}' if code else ''}. Press Enter to close]")
    except (EOFError, KeyboardInterrupt):
        pass
    return OK


def run_program(args) -> int:
    program, code = build_program(args)
    if program is None:
        return code
    try:
        code = subprocess.run([program]).returncode
    except KeyboardInterrupt:
        return 130
    return code if code >= 0 else 128 - code  # on Linux and macOS a crash gives a negative number


def build_command(args) -> int:
    program, code = build_program(args)
    if program is not None:
        print(program)
    return code


def emit_command(args) -> int:
    source = read_source(args)
    if source is None:
        return BAD_USAGE
    code = to_cpp(args, compile_source(source))
    if code is None:
        return HAS_ERRORS
    print(code, end="")
    return OK


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args()
    try:
        return args.action(args)
    except ToolchainError as error:
        print(f"cmm: {error}", file=sys.stderr)
        return HAS_ERRORS


if __name__ == "__main__":
    sys.exit(main())
