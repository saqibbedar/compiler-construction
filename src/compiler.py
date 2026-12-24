# Runs the compiler passes in order and collects their errors

from dataclasses import dataclass, field

from diagnostics import Diagnostic, make_diagnostic
from lexer import Lexer
from lexer.tokens import Token, TokenType
from parser import Parser, Program
from semantic import SemanticAnalyzer


@dataclass
class Compilation:
    source: str
    tokens: list[Token] = field(default_factory=list)
    ast: Program | None = None
    analyzer: SemanticAnalyzer | None = None  # None if earlier errors stopped the semantic pass
    diagnostics: list[Diagnostic] = field(default_factory=list)


def decode_source(data: bytes) -> str:
    """Source files are UTF-8, with any line ending. Raises UnicodeDecodeError otherwise."""
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def compile_source(source: str) -> Compilation:
    result = Compilation(source)

    lexer = Lexer(source=source)
    result.tokens = lexer.scan_tokens()
    for error in lexer.errors:
        result.diagnostics.append(
            make_diagnostic("lexical", error.message, error.line, error.column, source, error.lexeme)
        )

    parser = Parser(tokens=result.tokens)
    result.ast = parser.parse()
    for error in parser.errors:
        if is_follow_up(error, bool(result.diagnostics)):
            continue
        token = error.token
        result.diagnostics.append(
            make_diagnostic("syntax", error.message, token.line, token.column, source, token.lexeme)
        )

    # types and names only make sense on a tree without syntax errors
    if not lexer.errors and not parser.errors:
        result.analyzer = SemanticAnalyzer()
        for error in result.analyzer.analyze(result.ast):
            result.diagnostics.append(
                make_diagnostic("semantic", error.message, error.line, error.column, source)
            )

    result.diagnostics.sort(key=lambda d: (d.line, d.column))
    return result


def is_follow_up(error, has_earlier_error: bool) -> bool:
    """True for a parse error that only repeats an earlier one.

    - The lexer already reported the text behind an ERROR token.
    - After a bad block header (such as a missing ':'), the parser trips over the
      block's indentation. The header error is the useful one.
    """
    if error.token.type == TokenType.ERROR:
        return True
    return (
        has_earlier_error
        and error.token.type in (TokenType.INDENT, TokenType.DEDENT)
        and error.message.startswith("Unexpected token")
    )
