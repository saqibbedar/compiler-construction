# One error format for every compiler pass, used by the terminal output and by editors

import re
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class Diagnostic:
    stage: str  # lexical, syntax or semantic
    message: str
    line: int  # 1-based
    column: int  # 1-based, counted in characters
    end_column: int  # first column after the error, on the same line

    def to_dict(self) -> dict:
        return asdict(self)

    def render(self, filename: str, source: str) -> str:
        """The error, followed by its source line with the wrong part underlined."""
        text = f"{filename}:{self.line}:{self.column}: {self.stage} error: {self.message}"
        lines = source.split("\n")
        code = lines[self.line - 1] if self.line <= len(lines) else ""
        if not code.strip():
            return text
        # keep tabs so the underline stays below the code
        padding = "".join("\t" if char == "\t" else " " for char in code[: self.column - 1])
        return f"{text}\n    {code}\n    {padding}{'^' * (self.end_column - self.column)}"


def make_diagnostic(stage: str, message: str, line: int, column: int, source: str, lexeme: str = "") -> Diagnostic:
    """Build a diagnostic. Without a lexeme, the word found at that position is marked."""
    line, column = max(line, 1), max(column, 1)
    if lexeme:
        width = len(lexeme.split("\n")[0])
    else:
        lines = source.split("\n")
        code = lines[line - 1] if line <= len(lines) else ""
        word = re.match(r"\w+", code[column - 1 :])
        width = len(word.group()) if word else 1
    return Diagnostic(stage, message, line, column, column + max(width, 1))
