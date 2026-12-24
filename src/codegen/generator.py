# C++ generator for the C-- language (Pass 4)
#
# Turns a checked program into C++20. It relies on the types the semantic analyzer stored on each
# expression, and leaves everything that can fail while running to runtime/cmm_runtime.hpp.
#
#   C--                          C++
#   variable or function x       u_x (so names such as 'double' cannot clash with C++)
#   global variable              static variable
#   local variable               declared at the top of its function (a function has one scope)
#   list, dict                   cmm::List, cmm::Dict (copies share their items)
#   tuple, function value        std::tuple, std::function
#   code outside functions       cmm_main()

import re
from dataclasses import fields
from pathlib import Path

from parser.ast import (
    AlternativesPattern, ArrowFunctionExpr, AssignmentStmt, AugmentedAssignStmt, BinaryExpr,
    BreakStmt, CallExpr, ConditionalExpr, ContinueStmt, DictExpr, Expression, ExpressionStmt,
    ForStmt, FunctionDefStmt, IdentifierExpr, IfStmt, IndexExpr, ListExpr, LiteralExpr, MatchStmt,
    MemberAccessExpr, Program, ReturnStmt, SliceExpr, StringInterpolationExpr, TupleExpr,
    UnaryExpr, VariableDeclStmt, WhileStmt,
)
from semantic import SemanticAnalyzer
from semantic.analyzer import Scope, Symbol, constant_int
from semantic.types import BOOL, FLOAT, INT, NONE, NUMBERS, STR, Type

RUNTIME_DIR = Path(__file__).parent / "runtime"

CPP_TYPES = {INT: "std::int64_t", FLOAT: "double", BOOL: "bool", STR: "std::string", NONE: "void"}
INT_FUNCTIONS = {"+": "add", "-": "subtract", "*": "multiply"}
NUMBER_FUNCTIONS = {"/": "divide", "//": "floor_divide", "%": "modulo", "**": "power"}
# C++ compilers need minutes for one function with a hundred statements that create texts or lists.
# In functions with more than this many, each of them becomes a small function through cmm::step.
LONG_FUNCTION = 10
CREATES_OBJECTS = re.compile(
    r"std::(string|tuple|function|pair)\b"
    r"|cmm::(?!(add|subtract|multiply|divide|floor_divide|modulo|power|negate|Range|get|set|length|to_int|to_float)\b)"
)
COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"', "`": "`", "{": "{", "}": "}"}


def generate(program: Program, analyzer: SemanticAnalyzer, source: str) -> str:
    """The C++ for a program that the analyzer accepted without errors."""
    return Generator(analyzer, source).program(program)


class Generator:
    def __init__(self, analyzer: SemanticAnalyzer, source: str) -> None:
        self.analyzer = analyzer
        self.source_lines = source.split("\n")
        self.lines: list[str] = []
        self.depth = 0
        self.temporaries = 0
        self.scope: Scope = analyzer.scopes[0]
        self.return_type = NONE
        self.pieces = 0  # statements of this function that create objects
        self.split = False  # give each of them its own C++ function?

    # ---------------------------------------------------------------- helpers

    def emit(self, text: str = "") -> None:
        self.lines.append("    " * self.depth + text if text else "")

    def open(self, text: str = "") -> None:
        self.emit(f"{text} {{".lstrip())
        self.depth += 1

    def close(self) -> None:
        self.depth -= 1
        self.emit("}")

    def source_comment(self, line: int) -> None:
        # a backslash at the end would pull the next C++ line into the comment
        self.emit(f"// {line}: {self.source_lines[line - 1].strip()}".rstrip("\\"))

    def piece(self, code: str, is_statement: bool = False) -> str:
        """An expression or statement, split off if it is part of a long function."""
        if CREATES_OBJECTS.search(code):
            self.pieces += 1
            if self.split:
                return f"cmm::step([&] {{ {'' if is_statement else 'return '}{code}; }})"
        return code

    def run(self, code: str) -> None:
        self.emit(self.piece(code, is_statement=True) + ";")

    def body(self, statements) -> None:
        """The statements of a whole function."""
        start, self.pieces = len(self.lines), 0
        self.block(statements)
        if self.pieces > LONG_FUNCTION:
            del self.lines[start:]
            self.split = True
            self.block(statements)
            self.split = False

    def temporary(self) -> str:
        self.temporaries += 1
        return f"t{self.temporaries}"

    def in_order(self, nodes, codes: list[str], build, keep_references: bool = True) -> str:
        """Build an expression from operands that must run left to right.

        C++ may run the operands of a call or operator in any order. That matters as soon as one of
        them calls a function, so those are stored one after the other first. A plain variable can
        stay in place, unless its content is read before the other operands have run
        (keep_references=False).
        """
        simple = (LiteralExpr, IdentifierExpr) if keep_references else LiteralExpr
        busy = [not isinstance(node, simple) for node in nodes]
        if sum(busy) < 2 or not any(map(has_call, nodes)):
            return build(codes)
        names = [self.temporary() for _ in codes]
        steps = " ".join(f"auto {name} = {code};" for name, code in zip(names, codes))
        return f"[&] {{ {steps} return {build(names)}; }}()"

    # ---------------------------------------------------------------- program

    def program(self, program: Program) -> str:
        functions = [stmt for stmt in program.statements if isinstance(stmt, FunctionDefStmt)]
        self.emit("// Generated by the C-- compiler. Changes here are lost: edit the .cmm file instead.")
        self.emit('#include "cmm_runtime.hpp"')
        self.emit()
        for name, symbol in self.scope.symbols.items():
            if symbol.kind == "variable":
                self.emit(f"static {cpp_type(symbol.type)} u_{name}{{}};")
        self.emit()
        for function in functions:
            self.emit(self.function_header(function) + ";")
        for function in functions:
            self.function(function)
        self.emit()
        self.open("static void cmm_main()")
        self.body([stmt for stmt in program.statements if not isinstance(stmt, FunctionDefStmt)])
        self.close()
        self.emit()
        self.emit("int main() { return cmm::run(cmm_main); }")
        return "\n".join(self.lines) + "\n"

    def function_header(self, node: FunctionDefStmt) -> str:
        *params, returns = self.analyzer.function_symbols[id(node)].type.args
        listed = ", ".join(f"{cpp_type(t)} u_{p.name}" for p, t in zip(node.params, params))
        return f"static {cpp_type(returns)} u_{node.name}({listed})"

    def function(self, node: FunctionDefStmt) -> None:
        outer = self.scope
        self.scope = self.analyzer.function_scopes[id(node)]
        self.return_type = self.analyzer.function_symbols[id(node)].type.args[-1]
        self.emit()
        self.open(self.function_header(node))
        self.emit(f"cmm::CallGuard guard({node.line});")
        params = {param.name for param in node.params}
        for name, symbol in self.scope.symbols.items():
            if name not in params:
                self.emit(f"{cpp_type(symbol.type)} u_{name}{{}};")
        self.body(node.body)
        self.close()
        self.scope = outer

    # ------------------------------------------------------------- statements

    def block(self, statements) -> None:
        for stmt in statements:
            self.source_comment(stmt.line)
            self.statement(stmt)

    def statement(self, node) -> None:
        if isinstance(node, ExpressionStmt):
            self.run(f"(void){self.expression(node.expression)}")
        elif isinstance(node, VariableDeclStmt):
            if node.value is not None:
                self.store(node.name, self.expression(node.value), node.value.type)
        elif isinstance(node, AssignmentStmt):
            self.assignment(node)
        elif isinstance(node, AugmentedAssignStmt):
            self.augmented_assignment(node)
        elif isinstance(node, IfStmt):
            self.open(f"if ({self.piece(self.expression(node.condition))})")
            self.block(node.then_branch)
            for condition, body in node.elif_branches:
                self.depth -= 1
                self.open(f"}} else if ({self.piece(self.expression(condition))})")
                self.block(body)
            if node.else_branch is not None:
                self.depth -= 1
                self.open("} else")
                self.block(node.else_branch)
            self.close()
        elif isinstance(node, WhileStmt):
            self.open(f"while ({self.piece(self.expression(node.condition))})")
            self.block(node.body)
            self.close()
        elif isinstance(node, ForStmt):
            self.for_statement(node)
        elif isinstance(node, MatchStmt):
            self.match_statement(node)
        elif isinstance(node, ReturnStmt):
            value = "" if node.value is None else " " + self.piece(self.convert(node.value, self.return_type))
            self.emit(f"return{value};")
        elif isinstance(node, BreakStmt):
            self.emit("break;")
        elif isinstance(node, ContinueStmt):
            self.emit("continue;")
        else:
            raise TypeError(f"no C++ for {type(node).__name__}")

    def store(self, name: str, code: str, actual: Type) -> None:
        """Set a variable; its type may need a conversion, such as int to float."""
        self.run(f"u_{name} = {cast(code, actual, self.scope.symbols[name].type)}")

    def assignment(self, node: AssignmentStmt) -> None:
        target, value = node.target, node.value
        if isinstance(target, IdentifierExpr):
            self.store(target.name, self.expression(value), value.type)
            return
        # as in Python, the value is worked out before the place it goes to
        container, index = target.target, target.index
        codes = [self.convert(value, target.type), self.expression(container), self.convert(index, index_type(container))]
        line = target.line
        self.run(self.in_order(
            [value, container, index], codes, lambda c: f"cmm::set({line}, {c[1]}, {c[2]}, {c[0]})"
        ))

    def augmented_assignment(self, node: AugmentedAssignStmt) -> None:
        target, line, op = node.target, node.op.line, node.op.lexeme.rstrip("=")
        current = target.type
        _, wanted, build = self.operation(line, op, current, node.value.type)
        value = self.convert(node.value, wanted)
        if isinstance(target, IdentifierExpr):
            name = f"u_{target.name}"
            if current.name == "list":
                self.run(change_list(line, op, name, value))
            elif current == STR and op == "+":
                self.run(f"{name} += {value}")
            else:
                self.run(f"{name} = {build([name, value])}")
            return
        # the container and the index are worked out only once
        container, index, old = self.temporary(), self.temporary(), self.temporary()
        self.open()
        self.emit(f"const auto {container} = {self.piece(self.expression(target.target))};")
        self.emit(f"const auto {index} = {self.piece(self.convert(target.index, index_type(target.target)))};")
        self.emit(f"const auto {old} = cmm::get({target.line}, {container}, {index});")
        if current.name == "list":
            self.run(change_list(line, op, old, value))
        else:
            self.run(f"cmm::set({target.line}, {container}, {index}, {build([old, value])})")
        self.close()

    def is_range_call(self, node) -> bool:
        return (
            isinstance(node, CallExpr) and isinstance(node.callee, IdentifierExpr) and node.callee.name == "range"
            and find_symbol(self.scope, "range").kind == "built-in"
        )

    def range(self, line: int, bounds) -> str:
        codes = [self.expression(bound) for bound in bounds]
        start = "0, " if len(bounds) == 1 else ""
        return self.in_order(bounds, codes, lambda c: f"cmm::Range({line}, {start}{', '.join(c)})")

    def for_statement(self, node: ForStmt) -> None:
        iterable = node.iterable
        # ranges are counted, without building a list first
        if isinstance(iterable, BinaryExpr) and iterable.op.lexeme == "..":
            items = self.range(iterable.line, [iterable.left, iterable.right])
        elif self.is_range_call(iterable):
            items = self.range(iterable.line, iterable.arguments)
        else:
            items = f"cmm::each({iterable.line}, {self.expression(iterable)})"
        item_type = STR if iterable.type == STR else iterable.type.args[0]
        # the loop has its own counter, so the body may change the variable freely, as in Python
        item = self.temporary()
        self.open(f"for (const auto {item} : {self.piece(items)})")
        if isinstance(node.target, tuple):
            for number, name in enumerate(node.target):
                self.store(name, f"std::get<{number}>({item})", item_type.args[number])
        else:
            self.store(node.target, item, item_type)
        self.block(node.body)
        self.close()

    def match_statement(self, node: MatchStmt) -> None:
        # not a C++ switch: 'break' inside a case must leave the loop around the match
        subject, done = self.temporary(), self.temporary()
        self.open()
        self.emit(f"const auto {subject} = {self.piece(self.expression(node.subject))};")
        self.emit(f"bool {done} = false;")
        for case in node.cases:
            tests: list[str] = []
            names: list[tuple[str, str, Type]] = []
            self.pattern(case.pattern, subject, node.subject.type, tests, names)
            self.source_comment(case.line)
            self.open(f"if ({' && '.join([f'!{done}', *map(self.piece, tests)])})")
            for name, code, actual in names:
                self.store(name, code, actual)
            if case.guard is not None:
                self.open(f"if ({self.piece(self.expression(case.guard))})")
            self.emit(f"{done} = true;")
            self.block(case.body)
            if case.guard is not None:
                self.close()
            self.close()
        self.close()

    def pattern(self, node, code: str, actual: Type, tests: list, names: list) -> None:
        """Collect the C++ tests a pattern needs, and the variables it sets."""
        if isinstance(node, IdentifierExpr):
            if node.name != "_":
                names.append((node.name, code, actual))
        elif isinstance(node, TupleExpr):
            for number, (element, item) in enumerate(zip(node.elements, actual.args)):
                self.pattern(element, f"std::get<{number}>({code})", item, tests, names)
        elif isinstance(node, AlternativesPattern):
            options = []
            for option in node.options:
                option_tests: list[str] = []
                self.pattern(option, code, actual, option_tests, names)
                options.append(f"({' && '.join(option_tests) or 'true'})")
            tests.append(f"({' || '.join(options)})")
        else:
            left, right, build = self.operation(node.line, "==", actual, node.type)
            tests.append(build([cast(code, actual, left), self.convert(node, right)]))

    # ------------------------------------------------------------ expressions

    def convert(self, node, wanted: Type) -> str:
        """An expression, turned into the type its surroundings need."""
        return cast(self.expression(node), node.type, wanted)

    def expression(self, node) -> str:
        if isinstance(node, LiteralExpr):
            return self.literal(node)
        if isinstance(node, IdentifierExpr):
            if find_symbol(self.scope, node.name).kind == "function":
                return f"{cpp_type(node.type)}(u_{node.name})"
            return f"u_{node.name}"
        if isinstance(node, BinaryExpr):
            return self.binary(node)
        if isinstance(node, UnaryExpr):
            if node.op.lexeme == "not":
                return f"(!{self.expression(node.operand)})"
            operand = self.convert(node.operand, node.type)
            if node.op.lexeme == "+":
                return operand
            return f"(-{operand})" if node.type == FLOAT else f"cmm::negate({node.line}, {operand})"
        if isinstance(node, ConditionalExpr):
            first, second = (self.convert(e, node.type) for e in (node.true_expr, node.false_expr))
            return f"({self.expression(node.condition)} ? {first} : {second})"
        if isinstance(node, CallExpr):
            return self.call(node)
        if isinstance(node, StringInterpolationExpr):
            return self.interpolation(node)
        if isinstance(node, IndexExpr):
            return self.index(node)
        if isinstance(node, ArrowFunctionExpr):
            return self.arrow_function(node)
        # collections: C++ runs the items of a braced list left to right
        if isinstance(node, ListExpr):
            item = node.type.args[0]
            return f"cmm::make_list<{cpp_type(item)}>({{{', '.join(self.convert(e, item) for e in node.elements)}}})"
        if isinstance(node, DictExpr):
            key, value = node.type.args
            types = f"{cpp_type(key)}, {cpp_type(value)}"
            pairs = [f"std::pair<{types}>{{{self.convert(k, key)}, {self.convert(v, value)}}}" for k, v in node.pairs]
            return f"cmm::make_dict<{types}>({{{', '.join(pairs)}}})"
        if isinstance(node, TupleExpr):
            return f"{cpp_type(node.type)}{{{', '.join(map(self.expression, node.elements))}}}"
        raise TypeError(f"no C++ for {type(node).__name__}")

    def literal(self, node: LiteralExpr) -> str:
        if node.type == INT:
            return f"INT64_C({node.value})"
        if node.type == FLOAT:
            return "HUGE_VAL" if node.value == float("inf") else repr(node.value)
        if node.type == BOOL:
            return "true" if node.value else "false"
        return cpp_string(unescape(node.value))

    def interpolation(self, node: StringInterpolationExpr) -> str:
        parts = list(node.parts)
        # the first and last pieces still carry the backticks
        parts[0] = parts[0][1:]
        parts[-1] = parts[-1][:-1]
        codes = [cpp_string(unescape(p)) if isinstance(p, str) else self.text(p) for p in parts if p != ""]
        return f"cmm::join({{{', '.join(codes)}}})"

    def text(self, node) -> str:
        return f"cmm::str({self.expression(node)})"

    def index(self, node: IndexExpr) -> str:
        target, index, line = node.target, node.index, node.line
        if isinstance(index, SliceExpr):
            bounds = [index.start, index.stop, index.step]
            given = [bound for bound in bounds if bound is not None]
            codes = [self.expression(target), *map(self.expression, given)]

            def build(parts: list[str]) -> str:
                left = iter(parts[1:])
                listed = ", ".join("std::nullopt" if bound is None else next(left) for bound in bounds)
                return f"cmm::slice({line}, {parts[0]}, {listed})"

            return self.in_order([target, *given], codes, build)
        if target.type.name == "tuple":
            position = constant_int(index) % len(target.type.args)
            return f"std::get<{position}>({self.expression(target)})"
        codes = [self.expression(target), self.convert(index, index_type(target))]
        return self.in_order([target, index], codes, lambda c: f"cmm::get({line}, {c[0]}, {c[1]})")

    def arrow_function(self, node: ArrowFunctionExpr) -> str:
        *params, returns = node.type.args
        outer = self.scope
        self.scope = self.analyzer.function_scopes[id(node)]
        listed = ", ".join(f"{cpp_type(t)} u_{p.name}" for p, t in zip(node.params, params))
        body = self.convert(node.body, returns)
        self.scope = outer
        # [=] keeps the current values of local variables, so the function can outlive them
        return (
            f"{cpp_type(node.type)}([=]({listed}) -> {cpp_type(returns)} "
            f"{{ cmm::CallGuard guard({node.line}); return {body}; }})"
        )

    def binary(self, node: BinaryExpr) -> str:
        left, right, op = node.left, node.right, node.op.lexeme
        if op in ("and", "or"):
            return f"({self.expression(left)} {'&&' if op == 'and' else '||'} {self.expression(right)})"
        first, second, build = self.operation(node.op.line, op, left.type, right.type)
        return self.in_order([left, right], [self.convert(left, first), self.convert(right, second)], build)

    def operation(self, line: int, op: str, left: Type, right: Type):
        """How to run an operator: the types both sides must be turned into, and the code to join them."""
        if op == "..":
            return INT, INT, lambda c: f"cmm::to_list(cmm::Range({line}, {c[0]}, {c[1]}))"
        if left in NUMBERS and right in NUMBERS:
            shared = FLOAT if op == "/" or FLOAT in (left, right) else INT
            if op in COMPARISONS or (shared == FLOAT and op in INT_FUNCTIONS):
                return shared, shared, lambda c: f"({c[0]} {op} {c[1]})"
            name = NUMBER_FUNCTIONS.get(op) or INT_FUNCTIONS[op]
            return shared, shared, lambda c: f"cmm::{name}({line}, {c[0]}, {c[1]})"
        if op == "*":
            if left == INT:
                return left, right, lambda c: f"cmm::repeat({line}, {c[1]}, {c[0]})"
            return left, right, lambda c: f"cmm::repeat({line}, {c[0]}, {c[1]})"
        if op == "+" and left.name != "str":
            name = "cmm::concat" if left.name == "list" else "std::tuple_cat"
            return left, right, lambda c: f"{name}({c[0]}, {c[1]})"
        return left, right, lambda c: f"({c[0]} {op} {c[1]})"

    # ------------------------------------------------------------------ calls

    def call(self, node: CallExpr) -> str:
        callee, args, line = node.callee, node.arguments, node.line
        if isinstance(callee, IdentifierExpr):
            kind = find_symbol(self.scope, callee.name).kind
            if kind == "built-in":
                return self.built_in_call(node, callee.name)
            if kind == "function":
                codes = [self.convert(arg, wanted) for arg, wanted in zip(args, callee.type.args)]
                return self.in_order(args, codes, lambda c: f"u_{callee.name}({', '.join(c)})")

        codes = [self.convert(arg, wanted) for arg, wanted in zip(args, callee.type.args)]
        if isinstance(callee, MemberAccessExpr):
            place = f"{line}, " if callee.member == "pop" else ""  # the only method that can fail
            codes.insert(0, self.expression(callee.target))
            return self.in_order([callee.target, *args], codes, lambda c: f"cmm::{callee.member}({place}{', '.join(c)})")
        codes.insert(0, self.expression(callee))
        return self.in_order([callee, *args], codes, lambda c: f"cmm::callable({line}, {c[0]})({', '.join(c[1:])})")

    def built_in_call(self, node: CallExpr, name: str) -> str:
        args = node.arguments
        if name == "print":
            # as in Python, every argument is worked out before the first one becomes text
            codes = [self.expression(arg) for arg in args]
            return self.in_order(
                args, codes, lambda c: f"cmm::print({{{', '.join(f'cmm::str({code})' for code in c)}}})",
                keep_references=False,
            )
        if name == "range":
            return f"cmm::to_list({self.range(node.line, args)})"
        if name == "str":
            return self.text(args[0])
        if name == "len":
            return f"cmm::length({self.expression(args[0])})"
        codes = [str(node.line), *map(self.expression, args)]
        return f"cmm::{'input' if name == 'input' else 'to_' + name}({', '.join(codes)})"


def cpp_type(wanted: Type) -> str:
    if wanted in CPP_TYPES:
        return CPP_TYPES[wanted]
    args = [cpp_type(arg) for arg in wanted.args]
    if wanted.name == "fn":
        return f"std::function<{args[-1]}({', '.join(args[:-1])})>"
    return f"{ {'list': 'cmm::List', 'dict': 'cmm::Dict', 'tuple': 'std::tuple'}[wanted.name] }<{', '.join(args)}>"


def cast(code: str, actual: Type, wanted: Type) -> str:
    return code if actual == wanted else f"static_cast<{cpp_type(wanted)}>({code})"


def index_type(container) -> Type:
    return container.type.args[0] if container.type.name == "dict" else INT


def change_list(line: int, op: str, name: str, value: str) -> str:
    """xs += ys and xs *= n change the list itself, for every variable that shares it."""
    if op == "+":
        return f"cmm::extend({name}, {value})"
    return f"cmm::replace({name}, cmm::repeat({line}, {name}, {value}))"


def find_symbol(scope: Scope, name: str) -> Symbol:
    while name not in scope.symbols:
        scope = scope.parent
    return scope.symbols[name]


def has_call(node) -> bool:
    """Does this expression call a function? Creating an arrow function does not run it."""
    if isinstance(node, (list, tuple)):
        return any(map(has_call, node))
    if not isinstance(node, Expression) or isinstance(node, ArrowFunctionExpr):
        return False
    return isinstance(node, CallExpr) or any(has_call(getattr(node, f.name)) for f in fields(node) if f.name != "type")


def unescape(text: str) -> str:
    """Replace escapes such as \\n. An unknown escape stays as written, as in Python."""
    result, i = [], 0
    while i < len(text):
        if text[i] == "\\" and text[i + 1 : i + 2] in ESCAPES:
            result.append(ESCAPES[text[i + 1]])
            i += 2
        else:
            result.append(text[i])
            i += 1
    return "".join(result)


def cpp_string(text: str) -> str:
    """A C++ string with exactly these characters, written in plain ASCII."""
    data = text.encode("utf-8")
    codes = [chr(b) if 32 <= b < 127 and b not in b'"\\' else f"\\{b:03o}" for b in data]
    # C++ compilers limit the length of one literal
    pieces = ["".join(codes[i : i + 8000]) for i in range(0, len(codes), 8000)] or [""]
    lengths = [min(8000, len(codes) - i) for i in range(0, len(codes), 8000)] or [0]
    parts = [f'std::string("{piece}", {length})' for piece, length in zip(pieces, lengths)]
    return parts[0] if len(parts) == 1 else f"({' + '.join(parts)})"
