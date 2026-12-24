# C-- type and scope rules

The grammar docs say what C-- code looks like. This page says what it means. Each rule has a test in
`tests/test_semantic.py`.

## Types

| Type | Example |
| :--- | :--- |
| `int`, `float` | `10`, `2.5` (64-bit each) |
| `str`, `bool` | `"hi"`, `true` |
| `list[T]` | `[1, 2]` |
| `dict[K, V]` | `{"a": 1}` (keys cannot be lists, dicts or functions) |
| `tuple[A, B]` | `(1, "a")` (indexed by a plain number: `t[0]`) |
| function | `fn(x: int) => x * 2` (this type cannot be written as an annotation yet) |

- A variable gets its type from its first value and keeps it.
- An `int` can be stored where a `float` is needed, not the other way round.
- `[]` and `{}` need a declared type: `xs: list[int] = []`.
- Lists and dicts are shared when assigned, as in Python. `xs += ys` and `xs *= 2` change the shared list.
- `keys()` and `values()` give a new list. Dicts keep the order in which keys were added.
- `len`, indexes and slices of a text count characters, not bytes.

## Functions

- Every parameter needs a type.
- An arrow function created inside a function keeps the values its local variables had at that moment.
  Globals are always read fresh.
- Without `->`, a function returns nothing. With it, every path must return a value.

## Operators

- `/` always gives a `float`. `//` and `%` round as in Python.
- Conditions, `and`, `or` and `not` need `bool`: write `if x > 0`, not `if x`.
- Comparisons cannot be chained: write `a < b and b < c`.
- `0..5` is 0, 1, 2, 3, 4.

## Scope

- A function has one scope, shared by its `if`, loop and `match` blocks.
- Assigning to a name inside a function creates a local variable. It never changes a global, so `x += 1`
  on a global is an error. Functions can read globals.
- A variable must be set on every path before it is used. A loop may run zero times, so a variable first
  set inside it cannot be used after it.

## Built-ins

`print`, `input`, `len`, `range`, `int`, `float`, `str`, `bool`. Lists have `append` and `pop`; dicts have
`keys` and `values`.

## While the program runs

- Operands and arguments run left to right.
- `match` tries its cases in order and runs the first that fits; if none fits, nothing happens.
- `print` shows bools as `true` and `false`, and floats as Python does.
- These stop the program with `[Runtime Error] Line N: ...` and exit code 1: division by zero, an `int` result
  that does not fit in 64 bits, text that is not a number in `int(...)` or `float(...)`, a range step of 0,
  `input` with nothing left to read, more than 10000 calls inside each other, an index outside a list or text,
  a missing dict key, `pop` on an empty list, a slice step of 0, and adding keys to a dict while looping over it.
- Text escapes: `\n \t \r \0 \\ \' \" \` \{ \}`. Any other backslash stays as written.

## Not supported yet

Classes, specs, imports, functions inside other blocks, list patterns in `match`, and `none` as a value.
