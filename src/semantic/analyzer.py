# Semantic analyzer for the C-- language (Pass 3)
#
# Walks the AST built by the parser and reports:
#   - names used before they are defined
#   - duplicate functions, classes and parameters
#   - type mismatches in declarations, assignments, operators, arguments and returns
#   - calls with the wrong number of arguments, or calls on non-functions
#   - 'return' outside a function, 'break' / 'continue' outside a loop
#
# A type is a string. "any" means "cannot be known before running", and never causes an error.

from dataclasses import dataclass, field

from parser.ast import (
    ArrowFunctionExpr, AssignmentStmt, AugmentedAssignStmt, BinaryExpr, BreakStmt, CallExpr,
    ClassDefStmt, ConditionalExpr, ContinueStmt, DictExpr, ExpressionStmt, FieldDecl, ForStmt,
    FunctionDefStmt, IdentifierExpr, IfStmt, ImportStmt, IndexExpr, ListExpr, LiteralExpr,
    MatchStmt, MemberAccessExpr, Program, ReturnStmt, SliceExpr, SpecDefStmt,
    StringInterpolationExpr, TupleExpr, UnaryExpr, VariableDeclStmt, WhileStmt,
)

ANY = "any"
NUMBERS = ("int", "float", "bool")
KNOWN_TYPES = {"int", "float", "str", "bool", "none", "list", "dict", "tuple", ANY}


@dataclass
class SemanticError:
    message: str
    line: int = 0
    column: int = 0

    def __str__(self) -> str:
        where = f"Line {self.line}, Column {self.column}: " if self.line else ""
        return f"[Semantic Error] {where}{self.message}"


@dataclass
class Symbol:
    type: str = ANY
    kind: str = "variable"  # variable, function, class, module
    params: list[str] | None = None  # parameter types, if callable and known
    returns: str = ANY


@dataclass
class Scope:
    parent: "Scope | None" = None
    symbols: dict[str, Symbol] = field(default_factory=dict)

    def lookup(self, name: str) -> Symbol | None:
        scope = self
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name]
            scope = scope.parent
        return None


class SemanticAnalyzer:
    def __init__(self) -> None:
        self.errors: list[SemanticError] = []
        self.scope = Scope()
        self.return_type: str | None = None  # None while outside a function
        self.loop_depth = 0
        # function bodies are checked after their surrounding code, so they can use later globals
        self.pending: list[tuple[FunctionDefStmt, Scope, bool]] = []

        self.scope.symbols.update({
            "print": Symbol(kind="function", returns="none"),
            "input": Symbol(kind="function", returns="str"),
            "len": Symbol(kind="function", returns="int"),
            "range": Symbol(kind="function", returns="list"),
            "int": Symbol(kind="function", returns="int"),
            "float": Symbol(kind="function", returns="float"),
            "str": Symbol(kind="function", returns="str"),
            "bool": Symbol(kind="function", returns="bool"),
        })

    def analyze(self, program: Program) -> list[SemanticError]:
        self.scope = Scope(parent=self.scope)  # global scope, above the built-ins
        self.hoist(program.statements)
        self.block(program.statements)
        while self.pending:
            self.function_body(*self.pending.pop(0))
        return self.errors

    # ---------------------------------------------------------------- helpers

    def error(self, node, message: str) -> None:
        self.errors.append(SemanticError(message, node.line, node.column))

    def type_of(self, annotation) -> str:
        if annotation is None:
            return ANY
        name = "none" if annotation.name == "None" else annotation.name
        symbol = self.scope.lookup(name)
        if name not in KNOWN_TYPES and (symbol is None or symbol.kind not in ("class", "module")):
            self.error(annotation, f"Unknown type '{name}'")
            return ANY
        return name

    def fits(self, expected: str, actual: str) -> bool:
        return ANY in (expected, actual) or expected == actual or (expected == "float" and actual == "int")

    def hoist(self, statements) -> None:
        """Declare functions and classes first, so they can be used above their definition."""
        for stmt in statements:
            if isinstance(stmt, ClassDefStmt):
                self.declare(stmt, stmt.name, Symbol(type=ANY, kind="class", returns=stmt.name))
        for stmt in statements:
            if isinstance(stmt, FunctionDefStmt):
                params = [self.type_of(p.type_annotation) for p in stmt.params]
                returns = self.type_of(stmt.return_type)
                self.declare(stmt, stmt.name, Symbol(kind="function", params=params, returns=returns))

    def declare(self, node, name: str, symbol: Symbol) -> None:
        old = self.scope.symbols.get(name)
        if old is not None:
            self.error(node, f"'{name}' is already defined in this scope")
        self.scope.symbols[name] = symbol

    def block(self, statements) -> None:
        for stmt in statements:
            self.statement(stmt)

    def loop(self, statements) -> None:
        self.loop_depth += 1
        self.block(statements)
        self.loop_depth -= 1

    def function_body(self, node: FunctionDefStmt, outer: Scope, is_method: bool) -> None:
        saved = self.scope, self.return_type, self.loop_depth
        self.scope = Scope(parent=outer)
        self.return_type = self.type_of(node.return_type)
        self.loop_depth = 0
        if is_method:
            self.scope.symbols["self"] = Symbol()
        seen = set()
        for param in node.params:
            if param.name in seen:
                self.error(param, f"Duplicate parameter '{param.name}'")
            seen.add(param.name)
            self.scope.symbols[param.name] = Symbol(type=self.type_of(param.type_annotation))
        self.hoist(node.body)
        self.block(node.body)
        if self.return_type not in (ANY, "none") and not self.always_returns(node.body):
            self.error(node, f"Function '{node.name}' must return '{self.return_type}' on every path")
        self.scope, self.return_type, self.loop_depth = saved

    def always_returns(self, statements) -> bool:
        for stmt in statements:
            if isinstance(stmt, ReturnStmt):
                return True
            if isinstance(stmt, IfStmt) and stmt.else_branch is not None:
                branches = [stmt.then_branch, stmt.else_branch] + [body for _, body in stmt.elif_branches]
                if all(self.always_returns(b) for b in branches):
                    return True
        return False

    # ------------------------------------------------------------- statements

    def statement(self, node) -> None:
        if isinstance(node, ExpressionStmt):
            self.expression(node.expression)
        elif isinstance(node, VariableDeclStmt):
            declared = self.type_of(node.type_annotation)
            if node.value is not None:
                actual = self.expression(node.value)
                if not self.fits(declared, actual):
                    self.error(node, f"Cannot assign '{actual}' to '{node.name}' of type '{declared}'")
            self.declare(node, node.name, Symbol(type=declared))
        elif isinstance(node, AssignmentStmt):
            self.assignment(node, node.target, self.expression(node.value))
        elif isinstance(node, AugmentedAssignStmt):
            value = self.expression(node.value)
            current = self.expression(node.target)
            result = self.binary(node, node.op.lexeme.rstrip("="), current, value)
            if not self.fits(current, result):
                self.error(node, f"'{node.op.lexeme}' would change the type from '{current}' to '{result}'")
        elif isinstance(node, FunctionDefStmt):
            self.pending.append((node, self.scope, False))
        elif isinstance(node, ClassDefStmt):
            for base in node.heritage:
                self.type_of(base)
            for member in node.members:
                item = member.definition
                if isinstance(item, FunctionDefStmt):
                    self.pending.append((item, self.scope, True))
                elif isinstance(item, FieldDecl):
                    declared = self.type_of(item.type_annotation)
                    if item.init_value is not None:
                        actual = self.expression(item.init_value)
                        if not self.fits(declared, actual):
                            self.error(item, f"Field '{item.name}' is '{declared}', not '{actual}'")
        elif isinstance(node, IfStmt):
            self.expression(node.condition)
            self.block(node.then_branch)
            for condition, body in node.elif_branches:
                self.expression(condition)
                self.block(body)
            if node.else_branch is not None:
                self.block(node.else_branch)
        elif isinstance(node, WhileStmt):
            self.expression(node.condition)
            self.loop(node.body)
        elif isinstance(node, ForStmt):
            iterable = self.expression(node.iterable)
            if iterable in ("int", "float", "bool", "none"):
                self.error(node, f"Cannot loop over '{iterable}'")
            item = ANY
            if isinstance(node.iterable, BinaryExpr) and node.iterable.op.lexeme == "..":
                item = "int"
            elif iterable == "str":
                item = "str"
            self.scope.symbols[node.target] = Symbol(type=item)
            self.loop(node.body)
        elif isinstance(node, MatchStmt):
            self.expression(node.subject)
            for case in node.cases:
                if not (isinstance(case.pattern, IdentifierExpr) and case.pattern.name == "_"):
                    self.expression(case.pattern)
                if case.guard is not None:
                    self.expression(case.guard)
                self.block(case.body)
        elif isinstance(node, ReturnStmt):
            actual = self.expression(node.value) if node.value is not None else "none"
            if self.return_type is None:
                self.error(node, "'return' outside a function")
            elif not self.fits(self.return_type, actual):
                self.error(node, f"Function must return '{self.return_type}', not '{actual}'")
        elif isinstance(node, (BreakStmt, ContinueStmt)):
            if self.loop_depth == 0:
                word = "break" if isinstance(node, BreakStmt) else "continue"
                self.error(node, f"'{word}' outside a loop")
        elif isinstance(node, ImportStmt):
            if node.symbols:
                for name, alias in node.symbols:
                    if name != "*":
                        self.scope.symbols[alias or name] = Symbol(kind="module")
            else:
                self.scope.symbols[node.alias or node.module.split(".")[0]] = Symbol(kind="module")
        elif isinstance(node, SpecDefStmt):
            self.declare(node, node.name, Symbol(kind="class", returns=node.name))

    def assignment(self, node, target, actual: str) -> None:
        if isinstance(target, IdentifierExpr):
            symbol = self.scope.symbols.get(target.name)
            if symbol is None:  # first assignment creates the variable
                self.scope.symbols[target.name] = Symbol(type=actual)
                if actual == "function":
                    self.scope.symbols[target.name].kind = "function"
            elif symbol.kind in ("function", "class"):
                self.error(node, f"Cannot assign to {symbol.kind} '{target.name}'")
            elif not self.fits(symbol.type, actual):
                self.error(node, f"Cannot assign '{actual}' to '{target.name}' of type '{symbol.type}'")
        elif isinstance(target, (IndexExpr, MemberAccessExpr)):
            self.expression(target)
        else:
            self.error(node, "This cannot be assigned to")

    # ------------------------------------------------------------ expressions

    def expression(self, node) -> str:
        if isinstance(node, LiteralExpr):
            return "none" if node.value is None else type(node.value).__name__
        if isinstance(node, IdentifierExpr):
            symbol = self.scope.lookup(node.name)
            if symbol is None:
                self.error(node, f"'{node.name}' is not defined")
                return ANY
            return "function" if symbol.kind == "function" else symbol.type
        if isinstance(node, BinaryExpr):
            left = self.expression(node.left)
            right = self.expression(node.right)
            return self.binary(node, node.op.lexeme, left, right)
        if isinstance(node, UnaryExpr):
            operand = self.expression(node.operand)
            if node.op.lexeme == "not":
                return "bool"
            if operand not in (*NUMBERS, ANY):
                self.error(node, f"Cannot apply '{node.op.lexeme}' to '{operand}'")
                return ANY
            return "int" if operand == "bool" else operand
        if isinstance(node, ConditionalExpr):
            self.expression(node.condition)
            first = self.expression(node.true_expr)
            second = self.expression(node.false_expr)
            return first if first == second else ANY
        if isinstance(node, CallExpr):
            return self.call(node)
        if isinstance(node, IndexExpr):
            target = self.expression(node.target)
            self.expression(node.index)
            if target in ("int", "float", "bool", "none"):
                self.error(node, f"'{target}' cannot be indexed")
            return "str" if target == "str" else ANY
        if isinstance(node, SliceExpr):
            for part in (node.start, node.stop, node.step):
                if part is not None and self.expression(part) not in ("int", ANY):
                    self.error(part, "Slice bounds must be 'int'")
            return ANY
        if isinstance(node, MemberAccessExpr):
            self.expression(node.target)
            return ANY
        if isinstance(node, (ListExpr, TupleExpr)):
            for element in node.elements:
                self.expression(element)
            return "list" if isinstance(node, ListExpr) else "tuple"
        if isinstance(node, DictExpr):
            for key, value in node.pairs:
                self.expression(key)
                self.expression(value)
            return "dict"
        if isinstance(node, StringInterpolationExpr):
            for part in node.parts:
                if not isinstance(part, str):
                    self.expression(part)
            return "str"
        if isinstance(node, ArrowFunctionExpr):
            saved = self.scope
            self.scope = Scope(parent=saved)
            for param in node.params:
                self.scope.symbols[param.name] = Symbol(type=self.type_of(param.type_annotation))
            declared = self.type_of(node.return_type)
            actual = self.expression(node.body)
            if not self.fits(declared, actual):
                self.error(node, f"Arrow function must return '{declared}', not '{actual}'")
            self.scope = saved
            return "function"
        return ANY

    def binary(self, node, op: str, left: str, right: str) -> str:
        if op in ("==", "!=", "and", "or"):
            return "bool"
        unknown = ANY in (left, right)
        numeric = left in NUMBERS and right in NUMBERS
        number = "float" if "float" in (left, right) else "int"
        if op in ("<", "<=", ">", ">="):
            if unknown or numeric or left == right == "str":
                return "bool"
        elif op == "..":
            if all(t in ("int", ANY) for t in (left, right)):
                return "list"
        elif unknown:
            return ANY
        elif numeric:
            return "float" if op == "/" else number
        elif op == "+" and left == right and left in ("str", "list", "tuple"):
            return left
        elif op == "*" and {left, right} in ({"str", "int"}, {"list", "int"}):
            return left if right == "int" else right
        self.error(node, f"Operator '{op}' does not work between '{left}' and '{right}'")
        return ANY

    def call(self, node: CallExpr) -> str:
        actual = [self.expression(arg) for arg in node.arguments]
        if not isinstance(node.callee, IdentifierExpr):
            self.expression(node.callee)
            return ANY
        name = node.callee.name
        symbol = self.scope.lookup(name)
        if symbol is None:
            self.error(node, f"Function '{name}' is not defined")
            return ANY
        if symbol.kind not in ("function", "class"):
            if symbol.type not in (ANY, "function"):
                self.error(node, f"'{name}' is not a function")
            return ANY
        if symbol.params is not None:
            if len(actual) != len(symbol.params):
                self.error(node, f"'{name}' takes {len(symbol.params)} argument(s), got {len(actual)}")
            for number, (expected, got) in enumerate(zip(symbol.params, actual), start=1):
                if not self.fits(expected, got):
                    self.error(node, f"Argument {number} of '{name}' should be '{expected}', not '{got}'")
        return symbol.returns
