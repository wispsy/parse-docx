"""A bounded, dependency-free DOCX parser."""

from .parser import (
    Document,
    HeaderFooter,
    Limits,
    Note,
    Paragraph,
    ParseError,
    Run,
    Table,
    TableCell,
    TableRow,
    load,
    loads,
    parse,
)

__all__ = [
    "Document",
    "HeaderFooter",
    "Limits",
    "Note",
    "Paragraph",
    "ParseError",
    "Run",
    "Table",
    "TableCell",
    "TableRow",
    "load",
    "loads",
    "parse",
]
