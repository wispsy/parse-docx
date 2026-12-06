# Supported features and API

`parse_docx.load(path, *, limits=None)` reads a filesystem path.
`parse_docx.loads(data, *, limits=None)` parses DOCX bytes already in memory;
`parse` is an alias for `loads`. They return an immutable `Document`.
Malformed packages, invalid XML, and limit breaches raise `ParseError`, whose
stable `code` identifies the failure.

`Document.blocks` contains body paragraphs and tables in source order.
Paragraphs contain ordered `Run` objects with text, bold, italic, underline,
and an optional inert hyperlink target. Paragraphs also expose the resolved
style name, heading level, list number/level/format, and source part. Tables
contain rows, cells, and recursively parsed cell blocks. `Document.text`
projects body paragraphs and tables into plain text; table cells are separated
by tabs and rows by newlines. List markers are included where numbering data is
available.

`Document.headers`, `Document.footers`, `Document.footnotes`, and
`Document.endnotes` expose referenced sections and notes separately; they are
not duplicated in `Document.text`. Runs in all parts identify their source
package part.

The initial release handles common WordprocessingML paragraphs, runs, tables,
heading styles, basic decimal and bullet numbering, hyperlinks, section
headers/footers, and footnotes/endnotes. It does not render page layout, resolve
fields, apply themes, or interpret embedded media. Revision-deleted text,
instructions, drawings, and unsupported markup are omitted from text output.
Unknown XML elements are ignored; strict OOXML namespaces are not supported;
the original DOCX bytes are not retained.

`Limits` defaults to 128 MiB compressed input, 256 MiB total declared
uncompressed package size, 16 MiB per package part, 4,096 package entries, and a
maximum compression ratio of 200:1. Customize these values to suit the
workload. Limits must be positive integers.
