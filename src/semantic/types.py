# Types of the C-- language: int, list[int], dict[str, int], tuple[int, str], fn(int) -> int ...

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Type:
    name: str
    args: tuple["Type", ...] = ()  # for "fn": the parameter types, then the return type

    def __str__(self) -> str:
        if self.name == "fn":
            return "fn" + signature(self.args[:-1], self.args[-1])
        if self.args:
            return f"{self.name}[{', '.join(map(str, self.args))}]"
        return self.name

    def contains(self, name: str) -> bool:
        return self.name == name or any(arg.contains(name) for arg in self.args)


INT = Type("int")
FLOAT = Type("float")
STR = Type("str")
BOOL = Type("bool")
NONE = Type("none")  # the result of a function that returns nothing
# Stands in for an expression that already has an error, so one mistake is reported once.
# A program without errors never contains it.
UNKNOWN = Type("unknown")

SIMPLE_TYPES = {"int": INT, "float": FLOAT, "str": STR, "bool": BOOL}
NUMBERS = (INT, FLOAT, BOOL)


def list_of(item: Type) -> Type:
    return Type("list", (item,))


def dict_of(key: Type, value: Type) -> Type:
    return Type("dict", (key, value))


def tuple_of(*items: Type) -> Type:
    return Type("tuple", items)


def function(params, returns: Type) -> Type:
    return Type("fn", (*params, returns))


def signature(params, returns: Type) -> str:
    return f"({', '.join(map(str, params))}) -> {returns}"


def is_unknown(*types: Type) -> bool:
    return any(t.contains("unknown") for t in types)


def fits(expected: Type, actual: Type) -> bool:
    """Can a value of type 'actual' be stored where 'expected' is needed?"""
    if is_unknown(expected, actual) or expected == actual:
        return True
    if expected == FLOAT:
        return actual == INT
    # tuples cannot change, so their items may convert; lists and dicts are shared, so theirs may not
    if expected.name == actual.name == "tuple" and len(expected.args) == len(actual.args):
        return all(fits(e, a) for e, a in zip(expected.args, actual.args))
    return False


def common_type(first: Type, second: Type) -> Type | None:
    """The type able to hold both, or None."""
    if is_unknown(first, second):
        return UNKNOWN
    if fits(first, second):
        return first
    return second if fits(second, first) else None


def can_compare(first: Type, second: Type) -> bool:
    """Do == and != make sense between these types?"""
    if is_unknown(first, second):
        return True
    if first in NUMBERS and second in NUMBERS:
        return True
    return first == second and not first.contains("fn")


def can_be_key(key: Type) -> bool:
    return not any(key.contains(name) for name in ("list", "dict", "fn"))
