# Semantic analyzer for the C-- language (Pass 3)
#
# Walks the AST built by the parser, stores the type of every expression in its 'type' field
# (the C++ generator needs them), and reports:
#   - names that are not defined, or not set on every path before they are used
#   - duplicate functions, variables and parameters
#   - type mismatches in declarations, assignments, operators, conditions, arguments and returns
#   - calls with the wrong number of arguments, or calls on non-functions
#   - 'return' outside a function, 'break' / 'continue' outside a loop
#   - parts of the language that cannot run yet (classes, specs, imports ...)
#
# Scope rule: a function has one scope, shared by its 'if', loop and 'match' blocks.
# Assigning to a name inside a function creates a local variable, never changes a global.

from dataclasses import dataclass, field

from parser.ast import (
    AlternativesPattern, ArrowFunctionExpr, AssignmentStmt, AugmentedAssignStmt, BinaryExpr,
    BreakStmt, CallExpr, ClassDefStmt, ConditionalExpr, ContinueStmt, DictExpr, ExpressionStmt,
    ForStmt, FunctionDefStmt, IdentifierExpr, IfStmt, ImportStmt, IndexExpr, ListExpr,
    LiteralExpr, MatchStmt, MemberAccessExpr, Program, ReturnStmt, SliceExpr, SpecDefStmt,
    StringInterpolationExpr, TupleExpr, UnaryExpr, VariableDeclStmt, WhileStmt,
)

from .types import (
    BOOL, FLOAT, INT, NONE, NUMBERS, SIMPLE_TYPES, STR, UNKNOWN, Type, can_be_key, can_compare,
    common_type, dict_of, fits, function, is_unknown, list_of, signature, tuple_of,
)

BUILT_INS = ("print", "input", "len", "range", "int", "float", "str", "bool")
MAX_INT = 2**63 - 1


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
    type: Type = UNKNOWN
    kind: str = "variable"  # variable, function, built-in, class, module


@dataclass
class Scope:
    parent: "Scope | None" = None
    symbols: dict[str, Symbol] = field(default_factory=dict)
    name: str = "built-in"


class SemanticAnalyzer:
    def __init__(self) -> None:
        self.errors: list[SemanticError] = []
        self.scope = Scope(symbols={name: Symbol(kind="built-in") for name in BUILT_INS})
        self.scopes: list[Scope] = []  # every scope except the built-ins, kept for printing

        # State of the function being checked (or of the global code)
        self.frame = self.scope  # its scope
        self.frame_names: set[str] = set()  # every name it assigns anywhere
        self.assigned: set[str] | None = set()  # names certainly set by now; None = never reached
        self.current_function: FunctionDefStmt | None = None
        self.return_type = NONE
        self.breaks: list[list[set[str] | None]] = []  # per open loop: 'assigned' at each break

        self.function_symbols: dict[int, Symbol] = {}  # id of a function node -> its symbol
        self.function_scopes: dict[int, Scope] = {}  # id of a function node -> its scope

    def analyze(self, program: Program) -> list[SemanticError]:
        self.scope = self.frame = self.new_scope("global", self.scope)
        self.frame_names = assigned_names(program.statements)
        self.hoist(program.statements)
        self.block(program.statements)
        # function bodies are checked after the global code, so they can use any global
        for stmt in program.statements:
            if isinstance(stmt, FunctionDefStmt):
                self.function_body(stmt)
        return self.errors

    def symbol_table(self) -> str:
        """Every scope and its symbols as text, for printing after analyze()."""
        lines = []
        for scope in self.scopes:
            lines.append(f"\nScope: {scope.name} (parent: {scope.parent.name})")
            lines.append(f"  {'Name':<15} {'Kind':<10} Type")
            for name, symbol in scope.symbols.items():
                shown_type = str(symbol.type)
                if symbol.kind == "function":
                    shown_type = signature(symbol.type.args[:-1], symbol.type.args[-1])
                elif symbol.kind == "class":
                    shown_type = name
                lines.append(f"  {name:<15} {symbol.kind:<10} {shown_type}")
            if not scope.symbols:
                lines.append("  (empty)")
        return "\n".join(lines)

    # ---------------------------------------------------------------- helpers

    def new_scope(self, name: str, parent: Scope) -> Scope:
        scope = Scope(parent=parent, name=name)
        self.scopes.append(scope)
        return scope

    def error(self, node, message: str) -> Type:
        """Report an error. Returns UNKNOWN, so callers can use it as the type of the bad node."""
        self.errors.append(SemanticError(message, node.line, node.column))
        return UNKNOWN

    def find(self, name: str) -> tuple[Symbol | None, Scope | None]:
        scope = self.scope
        while scope is not None:
            if name in scope.symbols:
                return scope.symbols[name], scope
            if scope is self.frame and name in self.frame_names:
                return None, scope  # a variable of this function that has no value yet
            scope = scope.parent
        return None, None

    def type_of(self, annotation) -> Type:
        """The Type written in the source, such as list[int]."""
        name, args = annotation.name, annotation.type_args
        if name in SIMPLE_TYPES:
            if args:
                return self.error(annotation, f"'{name}' does not take types in '[ ]'")
            return SIMPLE_TYPES[name]
        if name in ("list", "dict", "tuple"):
            example = {"list": "list[int]", "dict": "dict[str, int]", "tuple": "tuple[int, str]"}[name]
            count = {"list": 1, "dict": 2, "tuple": max(len(args), 1)}[name]
            if len(args) != count:
                return self.error(annotation, f"'{name}' needs its item types, such as '{example}'")
            result = Type(name, tuple(self.type_of(arg) for arg in args))
            if name == "dict" and not can_be_key(result.args[0]):
                return self.error(annotation, f"'{result.args[0]}' cannot be a dict key")
            return result
        symbol, _ = self.find(name)
        if symbol is None or symbol.kind not in ("class", "module"):
            self.error(annotation, f"Unknown type '{name}'")
        return UNKNOWN  # classes and imports are reported where they are written

    def param_types(self, params) -> list[Type]:
        types, seen = [], set()
        for param in params:
            if param.name in seen:
                self.error(param, f"Duplicate parameter '{param.name}'")
            seen.add(param.name)
            if param.type_annotation is None:
                types.append(self.error(param, f"Parameter '{param.name}' needs a type, such as '{param.name}: int'"))
            else:
                types.append(self.type_of(param.type_annotation))
        return types

    def declare(self, node, name: str, symbol: Symbol) -> None:
        if name in self.scope.symbols:
            self.error(node, f"'{name}' is already defined in this scope")
        self.scope.symbols[name] = symbol

    def hoist(self, statements) -> None:
        """Declare functions first, so they can be called above their definition."""
        for stmt in statements:
            if isinstance(stmt, (ClassDefStmt, SpecDefStmt)):
                self.declare(stmt, stmt.name, Symbol(kind="class"))
        for stmt in statements:
            if isinstance(stmt, FunctionDefStmt):
                params = self.param_types(stmt.params)
                returns = self.type_of(stmt.return_type) if stmt.return_type else NONE
                symbol = Symbol(function(params, returns), "function")
                self.function_symbols[id(stmt)] = symbol
                self.declare(stmt, stmt.name, symbol)

    def function_body(self, node: FunctionDefStmt) -> None:
        *params, self.return_type = self.function_symbols[id(node)].type.args
        outer = self.scope
        self.scope = self.frame = self.new_scope(f"function {node.name}", outer)
        self.function_scopes[id(node)] = self.scope
        self.current_function = node
        for param, param_type in zip(node.params, params):
            self.scope.symbols[param.name] = Symbol(param_type)
        self.assigned = set(self.scope.symbols)
        self.frame_names = assigned_names(node.body)
        self.breaks = []
        self.block(node.body)
        if self.return_type != NONE and self.assigned is not None:
            self.error(node, f"Function '{node.name}' must return '{self.return_type}' on every path")
        self.scope = outer

    def set_variable(self, node, name: str, actual: Type) -> None:
        """Give a variable a value. The first time creates it, with the type of that value."""
        symbol = self.scope.symbols.get(name)
        if symbol is None:
            self.scope.symbols[name] = Symbol(actual)
        elif symbol.kind != "variable":
            self.error(node, f"Cannot assign to {symbol.kind} '{name}'")
        elif not fits(symbol.type, actual):
            self.error(node, f"Cannot assign '{actual}' to '{name}' of type '{symbol.type}'")
        if self.assigned is not None:
            self.assigned.add(name)

    # ------------------------------------------------------------- statements

    def block(self, statements) -> None:
        for stmt in statements:
            self.statement(stmt)

    def branch(self, start: set[str] | None, statements) -> set[str] | None:
        """Check a block that starts with the names in 'start' set; returns those set at its end."""
        self.assigned = copy_names(start)
        self.block(statements)
        return self.assigned

    def statement(self, node) -> None:
        if isinstance(node, ExpressionStmt):
            self.expression(node.expression)
        elif isinstance(node, VariableDeclStmt):
            declared = self.type_of(node.type_annotation)
            if node.value is not None:
                actual = self.value(node.value, declared)
                if not fits(declared, actual):
                    self.error(node, f"Cannot assign '{actual}' to '{node.name}' of type '{declared}'")
            self.declare(node, node.name, Symbol(declared))
            if node.value is not None and self.assigned is not None:
                self.assigned.add(node.name)
        elif isinstance(node, AssignmentStmt):
            self.assignment(node)
        elif isinstance(node, AugmentedAssignStmt):
            self.augmented_assignment(node)
        elif isinstance(node, FunctionDefStmt):
            # top-level functions were declared by hoist() and are checked at the end
            if id(node) not in self.function_symbols:
                self.error(node, "Functions inside other blocks are not supported yet")
                self.scope.symbols[node.name] = Symbol(kind="class")
        elif isinstance(node, IfStmt):
            self.if_statement(node)
        elif isinstance(node, WhileStmt):
            self.while_statement(node)
        elif isinstance(node, ForStmt):
            self.for_statement(node)
        elif isinstance(node, MatchStmt):
            self.match_statement(node)
        elif isinstance(node, ReturnStmt):
            self.return_statement(node)
        elif isinstance(node, (BreakStmt, ContinueStmt)):
            word = "break" if isinstance(node, BreakStmt) else "continue"
            if not self.breaks:
                self.error(node, f"'{word}' outside a loop")
                return
            if word == "break":
                self.breaks[-1].append(self.assigned)
            self.assigned = None
        elif isinstance(node, ClassDefStmt):
            self.error(node, "Classes are not supported yet")
            self.scope.symbols[node.name] = Symbol(kind="class")
        elif isinstance(node, SpecDefStmt):
            self.error(node, "Specs are not supported yet")
            self.scope.symbols[node.name] = Symbol(kind="class")
        elif isinstance(node, ImportStmt):
            self.error(node, "Imports are not supported yet")
            names = [alias or name for name, alias in node.symbols] or [node.alias or node.module.split(".")[0]]
            for name in names:
                self.scope.symbols[name] = Symbol(kind="module")

    def assignment(self, node: AssignmentStmt) -> None:
        target = node.target
        if isinstance(target, IdentifierExpr):
            symbol = self.scope.symbols.get(target.name)
            actual = self.value(node.value, symbol.type if symbol else None)
            self.set_variable(node, target.name, actual)
            target.type = self.scope.symbols[target.name].type
            return
        expected = self.changeable_item(target)
        actual = self.value(node.value, expected)
        if not fits(expected, actual):
            self.error(node.value, f"Cannot store '{actual}' where '{expected}' is needed")

    def augmented_assignment(self, node: AugmentedAssignStmt) -> None:
        target = node.target
        if isinstance(target, IdentifierExpr):
            current = self.value(target)
            symbol = self.scope.symbols.get(target.name)
            if symbol is not None and symbol.kind != "variable":
                self.error(node, f"Cannot assign to {symbol.kind} '{target.name}'")
                return
        else:
            current = self.changeable_item(target)
        value = self.value(node.value, current)
        result = self.binary(node.op, node.op.lexeme.rstrip("="), current, value)
        if not fits(current, result):
            self.error(node, f"'{node.op.lexeme}' would change the type from '{current}' to '{result}'")

    def changeable_item(self, target) -> Type:
        """Check the left side of an assignment such as xs[0] = 1; returns the item's type."""
        if not isinstance(target, IndexExpr):
            self.expression(target)
            return self.error(target, "This cannot be assigned to")
        item = self.expression(target)
        container = target.target.type
        if container.name in ("str", "tuple"):
            return self.error(target, f"The items of a '{container.name}' cannot be changed")
        if isinstance(target.index, SliceExpr):
            return self.error(target, "Assigning to a slice is not supported yet")
        return item

    def condition(self, node) -> None:
        actual = self.value(node)
        if not fits(BOOL, actual):
            self.error(node, f"A condition must be 'bool', not '{actual}'")

    def if_statement(self, node: IfStmt) -> None:
        self.condition(node.condition)
        start = self.assigned
        ends = [self.branch(start, node.then_branch)]
        for condition, body in node.elif_branches:
            self.assigned = copy_names(start)
            self.condition(condition)
            ends.append(self.branch(start, body))
        ends.append(self.branch(start, node.else_branch or []))
        self.assigned = set_on_all_paths(ends)

    def loop_body(self, start: set[str] | None, statements) -> list[set[str] | None]:
        self.breaks.append([])
        self.branch(start, statements)
        return self.breaks.pop()

    def while_statement(self, node: WhileStmt) -> None:
        self.condition(node.condition)
        start = copy_names(self.assigned)
        breaks = self.loop_body(start, node.body)
        # 'while true' only ends through a break; any other loop may run zero times
        endless = isinstance(node.condition, LiteralExpr) and node.condition.value is True
        self.assigned = set_on_all_paths(breaks) if endless else start

    def for_statement(self, node: ForStmt) -> None:
        iterable = self.value(node.iterable)
        if iterable.name in ("list", "dict"):
            item = iterable.args[0]
        elif iterable == STR:
            item = STR
        elif is_unknown(iterable):
            item = UNKNOWN
        else:
            item = self.error(node.iterable, f"Cannot loop over '{iterable}'")

        start = copy_names(self.assigned)
        if isinstance(node.target, tuple):
            if item.name == "tuple" and len(item.args) == len(node.target):
                items = item.args
            else:
                if not is_unknown(item):
                    self.error(node, f"Cannot split '{item}' into {len(node.target)} variables")
                items = [UNKNOWN] * len(node.target)
            for name, item_type in zip(node.target, items):
                self.set_variable(node, name, item_type)
        else:
            self.set_variable(node, node.target, item)
        self.loop_body(self.assigned, node.body)
        self.assigned = start

    def match_statement(self, node: MatchStmt) -> None:
        subject = self.value(node.subject)
        start = self.assigned
        ends = []
        matches_everything = False
        for case in node.cases:
            self.assigned = copy_names(start)
            always = self.pattern(case.pattern, subject)
            if case.guard is not None:
                self.condition(case.guard)
                always = False
            matches_everything = matches_everything or always
            ends.append(self.branch(self.assigned, case.body))
        if not matches_everything:
            ends.append(start)
        self.assigned = set_on_all_paths(ends)

    def pattern(self, node, subject: Type, in_alternatives: bool = False) -> bool:
        """Check a match pattern and set its names. Returns True if it matches every value."""
        node.type = subject
        if isinstance(node, IdentifierExpr):
            if node.name != "_":
                if in_alternatives:
                    self.error(node, f"The name '{node.name}' cannot be used in a case with several patterns")
                self.set_variable(node, node.name, subject)
            return True
        if isinstance(node, AlternativesPattern):
            return any([self.pattern(option, subject, True) for option in node.options])
        if isinstance(node, TupleExpr):
            if subject.name == "tuple" and len(subject.args) == len(node.elements):
                items = subject.args
            else:
                if not is_unknown(subject):
                    self.error(node, f"A pattern with {len(node.elements)} items cannot match '{subject}'")
                items = [UNKNOWN] * len(node.elements)
            return all([self.pattern(e, item, in_alternatives) for e, item in zip(node.elements, items)])
        if isinstance(node, ListExpr):
            self.error(node, "List patterns are not supported yet")
            for name in pattern_names(node):
                self.set_variable(node, name, UNKNOWN)
            return False
        number = node.operand if isinstance(node, UnaryExpr) and node.op.lexeme in "+-" else node
        if not isinstance(number, LiteralExpr):
            self.error(node, "A pattern must be a value, a name, '_' or a tuple of these")
            return False
        actual = self.value(node)
        if not can_compare(subject, actual):
            self.error(node, f"A '{actual}' pattern cannot match '{subject}'")
        return False

    def return_statement(self, node: ReturnStmt) -> None:
        if self.current_function is None:
            if node.value is not None:
                self.expression(node.value)
            self.error(node, "'return' outside a function")
            return
        name = self.current_function.name
        if node.value is None:
            if self.return_type != NONE:
                self.error(node, f"Function '{name}' must return '{self.return_type}'")
        elif self.return_type == NONE:
            actual = self.value(node.value)
            hint = "" if is_unknown(actual) else f", such as '-> {actual}'"
            self.error(node, f"Function '{name}' needs a return type to return a value{hint}")
        else:
            actual = self.value(node.value, self.return_type)
            if not fits(self.return_type, actual):
                self.error(node, f"Function must return '{self.return_type}', not '{actual}'")
        self.assigned = None

    # ------------------------------------------------------------ expressions

    def value(self, node, expected: Type | None = None) -> Type:
        """The type of an expression that must produce a value."""
        actual = self.expression(node, expected)
        if actual == NONE:
            actual = node.type = self.error(node, "This call returns nothing, so it has no value to use")
        return actual

    def expression(self, node, expected: Type | None = None) -> Type:
        """Find and store the type of an expression.

        'expected' is the type its surroundings need. It only guides literals: it gives [] a type,
        and lets [1, 2] be a list[float].
        """
        node.type = self.find_type(node, expected)
        return node.type

    def find_type(self, node, expected: Type | None) -> Type:
        if isinstance(node, LiteralExpr):
            if node.value is None:
                return self.error(node, "'none' as a value is not supported yet")
            if type(node.value) is int and node.value > MAX_INT:
                return self.error(node, f"This number is too large for 'int' (the maximum is {MAX_INT})")
            return SIMPLE_TYPES[type(node.value).__name__]
        if isinstance(node, IdentifierExpr):
            return self.identifier(node)
        if isinstance(node, BinaryExpr):
            left = self.value(node.left)
            right = self.value(node.right, left)
            return self.binary(node.op, node.op.lexeme, left, right)
        if isinstance(node, UnaryExpr):
            operand = self.value(node.operand)
            if is_unknown(operand):
                return UNKNOWN
            if node.op.lexeme == "not" and operand == BOOL:
                return BOOL
            if node.op.lexeme != "not" and operand in NUMBERS:
                return FLOAT if operand == FLOAT else INT
            return self.error(node, f"Cannot apply '{node.op.lexeme}' to '{operand}'")
        if isinstance(node, ConditionalExpr):
            self.condition(node.condition)
            first = self.value(node.true_expr, expected)
            second = self.value(node.false_expr, expected)
            result = common_type(first, second)
            return result or self.error(node, f"Both results must have the same type, not '{first}' and '{second}'")
        if isinstance(node, CallExpr):
            return self.call(node)
        if isinstance(node, IndexExpr):
            return self.index(node)
        if isinstance(node, MemberAccessExpr):
            target = self.value(node.target)
            if is_unknown(target):
                return UNKNOWN
            if self.method(target, node.member):
                return self.error(node, f"Call the method: '{node.member}(...)'")
            return self.error(node, f"'{target}' has no member '{node.member}'")
        if isinstance(node, ListExpr):
            wanted = expected.args[0] if expected and expected.name == "list" else None
            item = self.items(node, node.elements, wanted, "list", "xs: list[int] = []")
            return UNKNOWN if item == UNKNOWN else list_of(item)
        if isinstance(node, DictExpr):
            wanted_key, wanted_value = expected.args if expected and expected.name == "dict" else (None, None)
            example = "d: dict[str, int] = {}"
            key = self.items(node, [pair[0] for pair in node.pairs], wanted_key, "dict", example)
            if not node.pairs and key == UNKNOWN:
                return UNKNOWN
            value = self.items(node, [pair[1] for pair in node.pairs], wanted_value, "dict", example)
            if not can_be_key(key):
                return self.error(node, f"'{key}' cannot be a dict key")
            return UNKNOWN if UNKNOWN in (key, value) else dict_of(key, value)
        if isinstance(node, TupleExpr):
            wanted = [None] * len(node.elements)
            if expected and expected.name == "tuple" and len(expected.args) == len(wanted):
                wanted = expected.args
            return tuple_of(*[self.value(e, w) for e, w in zip(node.elements, wanted)])
        if isinstance(node, StringInterpolationExpr):
            for part in node.parts:
                if not isinstance(part, str):
                    self.printable(part)
            return STR
        if isinstance(node, ArrowFunctionExpr):
            return self.arrow_function(node)
        return self.error(node, "This expression is not supported yet")

    def identifier(self, node: IdentifierExpr) -> Type:
        symbol, scope = self.find(node.name)
        if scope is None:
            return self.error(node, f"'{node.name}' is not defined")
        if symbol is None:
            message = f"'{node.name}' is used before it is set"
            if self.frame.parent is not None and node.name in self.frame.parent.symbols:
                message += f" (this function has its own '{node.name}', because it assigns to it)"
            return self.error(node, message)
        if symbol.kind == "built-in":
            return self.error(node, f"The built-in '{node.name}' can only be called")
        if scope is self.frame and symbol.kind == "variable":
            if self.assigned is not None and node.name not in self.assigned:
                self.assigned.add(node.name)  # report each variable once
                return self.error(node, f"'{node.name}' may not be set here: some paths skip its assignment")
        return symbol.type

    def items(self, node, elements, wanted: Type | None, kind: str, example: str) -> Type:
        """The shared type of the items in a list, or of the keys or values in a dict."""
        if not elements:
            return wanted or self.error(node, f"An empty {kind} needs a declared type, such as '{example}'")
        result = wanted
        for element in elements:
            actual = self.value(element, result)
            if wanted is not None:
                if not fits(wanted, actual):
                    self.error(element, f"This {kind} holds '{wanted}', not '{actual}'")
                continue
            shared = actual if result is None else common_type(result, actual)
            if shared is None:
                return self.error(element, f"A {kind} holds one type: '{actual}' does not match '{result}'")
            result = shared
        return UNKNOWN if is_unknown(result) else result

    def index(self, node: IndexExpr) -> Type:
        target = self.value(node.target)
        if isinstance(node.index, SliceExpr):
            for part in (node.index.start, node.index.stop, node.index.step):
                if part is not None:
                    self.need(part, INT, "Slice bounds must be 'int'")
            if target.name in ("list", "str") or is_unknown(target):
                return target
            return self.error(node, f"'{target}' cannot be sliced")

        if target.name == "dict":
            key, value = target.args
            actual = self.value(node.index, key)
            if not fits(key, actual):
                self.error(node.index, f"The keys of this dict are '{key}', not '{actual}'")
            return value
        if target.name in ("list", "str", "tuple"):
            self.need(node.index, INT, "An index must be 'int'")
        else:
            self.value(node.index)
        if target.name == "list":
            return target.args[0]
        if target == STR:
            return STR
        if target.name == "tuple" and not is_unknown(target):
            position = constant_int(node.index)
            if position is None:
                return self.error(node.index, "A tuple index must be a plain number, such as 0")
            if not -len(target.args) <= position < len(target.args):
                return self.error(node.index, f"This tuple has {len(target.args)} item(s), so there is no [{position}]")
            return target.args[position]
        return UNKNOWN if is_unknown(target) else self.error(node, f"'{target}' cannot be indexed")

    def need(self, node, expected: Type, message: str) -> None:
        actual = self.value(node, expected)
        if not fits(expected, actual):
            self.error(node, f"{message}, not '{actual}'")

    def printable(self, node) -> None:
        if self.value(node).contains("fn"):
            self.error(node, "A function cannot be shown as text")

    def arrow_function(self, node: ArrowFunctionExpr) -> Type:
        params = self.param_types(node.params)
        declared = self.type_of(node.return_type) if node.return_type else None
        outer = self.scope
        self.scope = self.function_scopes[id(node)] = self.new_scope("arrow function", outer)
        for param, param_type in zip(node.params, params):
            self.scope.symbols[param.name] = Symbol(param_type)
        actual = self.expression(node.body, declared)
        self.scope = outer
        if declared is not None and not fits(declared, actual):
            self.error(node, f"Arrow function must return '{declared}', not '{actual}'")
        return function(params, declared or actual)

    def binary(self, op_token, op: str, left: Type, right: Type) -> Type:
        numeric = left in NUMBERS and right in NUMBERS
        if op in ("==", "!="):
            if can_compare(left, right):
                return BOOL
        elif is_unknown(left, right):
            return UNKNOWN
        elif op in ("and", "or"):
            if left == right == BOOL:
                return BOOL
        elif op in ("<", "<=", ">", ">="):
            if numeric or left == right == STR:
                return BOOL
        elif op == "..":
            if left == right == INT:
                return list_of(INT)
        elif numeric:
            return FLOAT if op == "/" or FLOAT in (left, right) else INT
        elif op == "+" and left.name == right.name == "tuple":
            return tuple_of(*left.args, *right.args)
        elif op == "+" and left == right and left.name in ("str", "list"):
            return left
        elif op == "*" and INT in (left, right):
            other = right if left == INT else left
            if other.name in ("str", "list"):
                return other
        return self.error(op_token, f"Operator '{op}' does not work between '{left}' and '{right}'")

    # ------------------------------------------------------------------ calls

    def call(self, node: CallExpr) -> Type:
        callee = node.callee
        if isinstance(callee, IdentifierExpr):
            name = f"'{callee.name}'"
            symbol, _ = self.find(callee.name)
            if symbol is not None and symbol.kind == "built-in":
                returns = self.built_in_call(node, callee.name)
                callee.type = function([arg.type for arg in node.arguments], returns)
                return returns
        elif isinstance(callee, MemberAccessExpr):
            name = f"'{callee.member}'"
            target = self.value(callee.target)
            signatures = self.method(target, callee.member)
            if signatures:
                # pick the version with this many arguments, else report against the last one
                counts = {len(s.args) - 1: s for s in signatures}
                callee.type = counts.get(len(node.arguments), signatures[-1])
                return self.arguments(node, name, callee.type)
            if not is_unknown(target):
                self.error(callee, f"'{target}' has no method '{callee.member}'")
            callee.type = UNKNOWN
            for arg in node.arguments:
                self.value(arg)
            return UNKNOWN
        else:
            name = "This function"
        callee_type = self.value(callee)
        if callee_type.name == "fn":
            return self.arguments(node, name, callee_type)
        for arg in node.arguments:
            self.value(arg)
        if is_unknown(callee_type):
            return UNKNOWN
        return self.error(node, f"{name} is not a function" if name != "This function" else "This is not a function")

    def arguments(self, node: CallExpr, name: str, callee: Type) -> Type:
        *params, returns = callee.args
        if len(node.arguments) != len(params):
            self.error(node, f"{name} takes {len(params)} argument(s), got {len(node.arguments)}")
        for number, arg in enumerate(node.arguments):
            expected = params[number] if number < len(params) else None
            actual = self.value(arg, expected)
            if expected is not None and not fits(expected, actual):
                self.error(arg, f"Argument {number + 1} of {name} should be '{expected}', not '{actual}'")
        return returns

    def method(self, target: Type, name: str) -> list[Type]:
        """The signatures of a method, or [] if the type does not have it."""
        if target.name == "list":
            item = target.args[0]
            return {
                "append": [function([item], NONE)],
                "pop": [function([], item), function([INT], item)],
            }.get(name, [])
        if target.name == "dict":
            key, value = target.args
            return {
                "keys": [function([], list_of(key))],
                "values": [function([], list_of(value))],
            }.get(name, [])
        return []

    def built_in_call(self, node: CallExpr, name: str) -> Type:
        args = node.arguments
        if name in ("print", "str"):
            for arg in args:
                self.printable(arg)
            types = [arg.type for arg in args]
        else:
            types = [self.value(arg) for arg in args]

        low, high = {"print": (0, None), "input": (0, 1), "range": (1, 3)}.get(name, (1, 1))
        returns = {
            "print": NONE, "input": STR, "len": INT, "range": list_of(INT),
        }.get(name) or SIMPLE_TYPES[name]
        if len(args) < low or (high is not None and len(args) > high):
            wanted = str(low) if low == high else f"{low} to {high}"
            self.error(node, f"'{name}' takes {wanted} argument(s), got {len(args)}")
            return returns

        for arg, actual in zip(args, types):
            if is_unknown(actual):
                continue
            if name == "input" and actual != STR:
                self.error(arg, f"The prompt of 'input' must be 'str', not '{actual}'")
            elif name == "range" and actual != INT:
                self.error(arg, f"'range' needs 'int', not '{actual}'")
            elif name == "len" and actual.name not in ("str", "list", "dict", "tuple"):
                self.error(arg, f"'{actual}' has no length")
            elif name in ("int", "float", "bool") and actual not in (*NUMBERS, STR):
                self.error(arg, f"Cannot convert '{actual}' to '{name}'")
        return returns


# ---------------------------------------------------------------------- names


def copy_names(names: set[str] | None) -> set[str] | None:
    return None if names is None else set(names)


def set_on_all_paths(ends: list[set[str] | None]) -> set[str] | None:
    """Combine the ends of several paths; paths that never get there (None) do not count."""
    reached = [names for names in ends if names is not None]
    return set.intersection(*reached) if reached else None


def constant_int(node) -> int | None:
    """The value of a plain number such as 1 or -1."""
    if isinstance(node, UnaryExpr) and node.op.lexeme == "-":
        value = constant_int(node.operand)
        return None if value is None else -value
    return node.value if isinstance(node, LiteralExpr) and type(node.value) is int else None


def pattern_names(node) -> set[str]:
    if isinstance(node, IdentifierExpr):
        return {node.name} - {"_"}
    children = node.options if isinstance(node, AlternativesPattern) else getattr(node, "elements", [])
    return set().union(*map(pattern_names, children))


def assigned_names(statements) -> set[str]:
    """Every variable these statements assign, including inside their blocks."""
    names: set[str] = set()
    for stmt in statements:
        if isinstance(stmt, VariableDeclStmt):
            names.add(stmt.name)
        elif isinstance(stmt, (AssignmentStmt, AugmentedAssignStmt)):
            if isinstance(stmt.target, IdentifierExpr):
                names.add(stmt.target.name)
        elif isinstance(stmt, IfStmt):
            for body in (stmt.then_branch, *(body for _, body in stmt.elif_branches), stmt.else_branch or []):
                names |= assigned_names(body)
        elif isinstance(stmt, WhileStmt):
            names |= assigned_names(stmt.body)
        elif isinstance(stmt, ForStmt):
            names |= {stmt.target} if isinstance(stmt.target, str) else set(stmt.target)
            names |= assigned_names(stmt.body)
        elif isinstance(stmt, MatchStmt):
            for case in stmt.cases:
                names |= pattern_names(case.pattern) | assigned_names(case.body)
    return names
