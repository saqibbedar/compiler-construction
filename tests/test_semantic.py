# The type and scope rules of C--, one small program per rule

import sys
import unittest
from dataclasses import fields, is_dataclass
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

from compiler import compile_source  # noqa: E402
from parser.ast import Expression, SliceExpr  # noqa: E402
from semantic.types import Type, is_unknown  # noqa: E402

VALID = {
    "inferred variables": "x = 10\nx = 20\nprice: float = 5\nprice = 7\n",
    "global read inside a function": "fn f() -> int:\n    return g\ng = 1\nprint(f())\n",
    "local shadows global": "x = 10\nfn f() -> str:\n    x = 'a'\n    return x\nx = 11\nprint(f())\n",
    "recursion and calls above the definition": "print(f(5))\nfn f(n: int) -> int:\n    if n < 2:\n        return 1\n    return n * f(n - 1)\n",
    "set in every branch": "a = 1\nif a > 0:\n    y = 1\nelif a < 0:\n    y = 2\nelse:\n    y = 3\nprint(y)\n",
    "a branch that returns does not count": "fn f(a: int) -> int:\n    if a > 0:\n        y = 1\n    else:\n        return 0\n    return y\n",
    "while true returns": "fn f() -> int:\n    while true:\n        return 1\n",
    "set before every break": "while true:\n    y = 1\n    if y > 0:\n        break\nprint(y)\n",
    "arithmetic": "a: float = 7 / 2\nb: int = 7 // 2 + 7 % 2 + 2 ** 3\nc: float = 1 + 2.5\nd = -b\n",
    "strings": "s = 'a' + 'b' * 3\nc = s[0]\nt = s[1:2]\nprint(`{s} {len(t)} {c}`)\n",
    "logic": "ok = not (1 < 2 and 'a' < 'b') or (1 == 1.0) == true\n",
    "conversions": "n = int(input('n? '))\nprint(str(n), float('1.5'), bool(n))\n",
    "lists": "xs: list[int] = []\nxs.append(1)\nxs[0] = 2\nxs[0] += 3\nxs += [4]\nys = xs[::2] + [5]\nn = xs.pop() + xs.pop(0)\n",
    "list literal adapts": "xs: list[float] = [1, 2]\nys = [1, 2.5]\nys.append(3)\nzs: list[list[int]] = [[], [1]]\n",
    "dicts": "d: dict[str, float] = {}\nd['a'] = 1\nfor k in d:\n    print(k, d[k])\nks: list[str] = d.keys()\nvs: list[float] = d.values()\n",
    "tuples": "t = (1, 'a')\nn: int = t[0]\ns: str = t[-1]\nu: tuple[float, str] = t\n",
    "loops": "for i in 0..3:\n    print(i + 1)\nfor c in 'abc':\n    print(c + '!')\nfor (n, s) in [(1, 'a')]:\n    print(n + 1, s + '!')\nfor i in range(5):\n    continue\n",
    "arrow functions": "twice = fn(x: int) => x * 2\nn: int = twice(4)\nfs = [twice]\nm: int = fs[0](1)\nshow = fn() => print(1)\nshow()\n",
    "match": "n = 2\nmatch n:\n    case 1, 2 => r = 'low'\n    case -5 => r = 'negative'\n    case y if y > 100 => r = str(y)\n    case _ => r = 'other'\nprint(r)\n",
    "match a tuple": "p = (1, 'a')\nmatch p:\n    case (0, _):\n        print(0)\n    case (n, s):\n        print(n + 1, s + '!')\n",
    "match returns on every path": "fn f(a: int) -> int:\n    match a:\n        case 1 => return 1\n        case other => return other\n",
    "conditional value": "x: float = 1 if true else 2.5\nxs: list[int] = [] if false else [1]\n",
    "break inside match inside loop": "while true:\n    match 1:\n        case _ => break\n",
}

# program -> (line, part of the message); every program must report exactly one error
INVALID = {
    "fn f(a):\n    print(a)\nf(1)\n": (1, "Parameter 'a' needs a type"),
    "f = fn(a) => a\nprint(f(1))\n": (1, "Parameter 'a' needs a type"),
    "fn f(a: int, a: int):\n    print(a)\n": (1, "Duplicate parameter 'a'"),
    "fn f():\n    return 1\n": (2, "needs a return type to return a value, such as '-> int'"),
    "fn f() -> int:\n    return\n": (2, "must return 'int'"),
    "fn f() -> int:\n    return 'a'\n": (2, "must return 'int', not 'str'"),
    "fn f(a: int) -> int:\n    if a > 0:\n        return 1\n": (1, "on every path"),
    "fn f():\n    print(1)\nfn f():\n    print(2)\n": (3, "already defined"),
    "fn f():\n    print(1)\nx = f()\n": (3, "returns nothing"),
    "fn f():\n    print(1)\nf = 2\n": (3, "Cannot assign to function 'f'"),
    "return 1\n": (1, "'return' outside a function"),
    "x = 10\nx = 'a'\n": (2, "Cannot assign 'str' to 'x' of type 'int'"),
    "x = 1\nx = 2.5\n": (2, "Cannot assign 'float' to 'x' of type 'int'"),
    "x = 7\nx /= 2\n": (2, "would change the type"),
    "x = 5\nif x:\n    print(x)\n": (2, "must be 'bool', not 'int'"),
    "while 'a':\n    print(1)\n": (1, "must be 'bool', not 'str'"),
    "print(1 < 2 < 3)\n": (1, "cannot be chained"),
    "print(1 and true)\n": (1, "'and' does not work between 'int' and 'bool'"),
    "print(1 == 'a')\n": (1, "'==' does not work"),
    "print('a' + 1)\n": (1, "'+' does not work between 'str' and 'int'"),
    "print(-'a')\n": (1, "Cannot apply '-' to 'str'"),
    "if false:\n    y = 1\nprint(y)\n": (3, "'y' may not be set here"),
    "for i in 0..3:\n    y = i\nprint(y)\n": (3, "'y' may not be set here"),
    "print(y)\ny = 1\n": (1, "'y' is used before it is set"),
    "x: int\nprint(x)\n": (2, "'x' may not be set here"),
    "x = 1\nfn f():\n    x += 1\n": (3, "this function has its own 'x'"),
    "x = 1\nfn f():\n    print(x)\n    x = 2\n": (3, "this function has its own 'x'"),
    "xs = []\n": (1, "An empty list needs a declared type"),
    "d = {}\n": (1, "An empty dict needs a declared type"),
    "xs = [1, 'a']\n": (1, "A list holds one type"),
    "xs: list = [1]\n": (1, "such as 'list[int]'"),
    "xs: list[int] = [1, 'a']\n": (1, "This list holds 'int', not 'str'"),
    "xs = [1]\nxs.append('a')\n": (2, "should be 'int', not 'str'"),
    "xs = [1]\nxs.push(2)\n": (2, "'list[int]' has no method 'push'"),
    "xs = [1]\nxs['a'] = 2\n": (2, "An index must be 'int'"),
    "xs = [1]\nxs[0] = 'a'\n": (2, "Cannot store 'str' where 'int' is needed"),
    "xs = [1]\nys: list[float] = xs\n": (2, "Cannot assign 'list[int]'"),
    "s = 'abc'\ns[0] = 'x'\n": (2, "cannot be changed"),
    "d = {'a': 1}\nprint(d[1])\n": (2, "keys of this dict are 'str'"),
    "d = {[1]: 1}\n": (1, "cannot be a dict key"),
    "t = (1, 'a')\nprint(t[2])\n": (2, "there is no [2]"),
    "t = (1, 'a')\ni = 0\nprint(t[i])\n": (3, "must be a plain number"),
    "for x in 5:\n    print(x)\n": (1, "Cannot loop over 'int'"),
    "for (a, b) in [1]:\n    print(a, b)\n": (1, "Cannot split 'int' into 2 variables"),
    "for i in 0..2:\n    print(i)\nfor i in 'ab':\n    print(i)\n": (3, "Cannot assign 'str' to 'i'"),
    "x = 1 if true else 'a'\n": (1, "same type"),
    "x = 5\nx(1)\n": (2, "'x' is not a function"),
    "fn f(a: int):\n    print(a)\nf(1, 2)\n": (3, "takes 1 argument(s), got 2"),
    "print(len(5))\n": (1, "has no length"),
    "print(int([1]))\n": (1, "Cannot convert 'list[int]' to 'int'"),
    "x = len\n": (1, "can only be called"),
    "fn f():\n    print(1)\nprint(f)\n": (3, "cannot be shown as text"),
    "x = 9223372036854775808\n": (1, "too large"),
    "match 1:\n    case 'a' => print(1)\n    case _ => print(2)\n": (2, "'str' pattern cannot match 'int'"),
    "match (1, 2):\n    case (a, b, c) => print(a, b, c)\n    case _ => print(2)\n": (2, "3 items cannot match"),
    "match 1:\n    case a, 2 => print(a)\n    case _ => print(2)\n": (2, "case with several patterns"),
    "x: thing = 1\n": (1, "Unknown type 'thing'"),
    "x = none\n": (1, "not supported yet"),
    "import math\nprint(math.pi)\n": (1, "Imports are not supported yet"),
    "spec S:\n    x: int\n": (1, "Specs are not supported yet"),
    "class P:\n    x: int\np = P(1)\nq: P = p\nprint(p.x + 1)\n": (1, "Classes are not supported yet"),
    "fn f():\n    fn g():\n        print(1)\n    g()\n": (2, "not supported yet"),
    "match [1]:\n    case [a] => print(a)\n    case _ => print(0)\n": (2, "List patterns are not supported yet"),
}


def expressions(node):
    """Every expression in a tree. Slices are only part of an index, so they have no type."""
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from expressions(item)
    elif is_dataclass(node) and not isinstance(node, Type):
        if isinstance(node, Expression) and not isinstance(node, SliceExpr):
            yield node
        for item in fields(node):
            if item.name != "type":
                yield from expressions(getattr(node, item.name))


def untyped(source: str) -> list:
    return [e for e in expressions(compile_source(source).ast) if e.type is None or is_unknown(e.type)]


class Rules(unittest.TestCase):
    def test_valid_programs(self):
        for name, source in VALID.items():
            with self.subTest(name):
                self.assertEqual([d.message for d in compile_source(source).diagnostics], [])
                self.assertEqual(untyped(source), [])

    def test_each_mistake_is_reported_exactly_once(self):
        for source, (line, message) in INVALID.items():
            with self.subTest(message, source=source):
                found = compile_source(source).diagnostics
                self.assertEqual([d.line for d in found], [line], [d.message for d in found])
                self.assertIn(message, found[0].message)


if __name__ == "__main__":
    unittest.main()
