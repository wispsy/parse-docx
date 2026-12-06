from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from parse_docx import (
    Document,
    Limits,
    Paragraph,
    ParseError,
    Table,
    load,
    loads,
    parse,
)

FIXTURE = Path(__file__).parent / "fixtures" / "basic"


def _docx(
    *,
    replacements: dict[str, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    parts = {
        path.relative_to(FIXTURE).as_posix(): path.read_bytes()
        for path in FIXTURE.rglob("*")
        if path.is_file()
    }
    parts.update(replacements or {})
    parts.update(extra or {})
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return output.getvalue()


def test_loads_preserves_block_order_formatting_and_source_parts() -> None:
    document = loads(_docx())

    assert isinstance(document, Document)
    assert document.source_part == "word/document.xml"
    assert [type(block) for block in document.blocks] == [
        Paragraph,
        Paragraph,
        Paragraph,
        Paragraph,
        Table,
    ]
    assert document.text == ("Title\nHello world and link!\n1. First\n2. Second\nA\tB")
    heading = document.blocks[0]
    assert isinstance(heading, Paragraph)
    assert heading.style == "heading 1"
    assert heading.heading_level == 1
    body = document.blocks[1]
    assert isinstance(body, Paragraph)
    assert [(run.text, run.bold, run.italic) for run in body.runs[:2]] == [
        ("Hello ", True, False),
        ("world", False, True),
    ]
    assert body.runs[2].hyperlink == "https://example.test/path"
    assert body.runs[2].source_part == "word/document.xml"


def test_headers_footers_footnotes_and_endnotes_are_separate() -> None:
    document = loads(_docx())

    assert document.headers[0].blocks[0].text == "Header text"
    assert document.footers[0].blocks[0].text == "Footer text"
    assert [(note.id, note.blocks[0].text) for note in document.footnotes] == [
        (1, "Footnote text")
    ]
    assert [(note.id, note.blocks[0].text) for note in document.endnotes] == [
        (2, "Endnote text")
    ]
    assert "Header text" not in document.text
    assert "Footnote text" not in document.text


def test_parse_alias_and_path_loader(tmp_path: Path) -> None:
    source = _docx()
    assert parse(source).text == loads(source).text
    path = tmp_path / "source.docx"
    path.write_bytes(source)
    assert load(path).text == loads(source).text
    assert load(str(path)).text == loads(source).text


@pytest.mark.parametrize(
    ("source", "code"),
    [
        (b"not a zip", "invalid-archive"),
        (_docx(extra={"../outside.xml": b"ignored"}), "invalid-entry-name"),
        (
            _docx(
                replacements={
                    "word/document.xml": (
                        b'<!DOCTYPE w:document [<!ENTITY x "boom">]>'
                        b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
                        b'wordprocessingml/2006/main"><w:body/></w:document>'
                    )
                }
            ),
            "unsafe-xml",
        ),
    ],
)
def test_invalid_or_unsafe_packages_fail_explicitly(source: bytes, code: str) -> None:
    with pytest.raises(ParseError) as error:
        loads(source)

    assert error.value.code == code


def test_internal_relationship_cannot_escape_package_root() -> None:
    source = _docx(
        replacements={
            "_rels/.rels": (
                b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                b'officeDocument/2006/relationships/officeDocument" Target="../outside.xml"/>'
                b"</Relationships>"
            )
        }
    )

    with pytest.raises(ParseError) as error:
        loads(source)

    assert error.value.code == "invalid-relationship"


def test_utf16_dtd_and_entity_declarations_are_rejected() -> None:
    xml = """<?xml version="1.0" encoding="UTF-16"?>
<!DOCTYPE w:document [<!ENTITY x "expanded">]>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body>
</w:document>
"""
    source = _docx(replacements={"word/document.xml": xml.encode("utf-16")})

    with pytest.raises(ParseError) as error:
        loads(source)

    assert error.value.code == "unsafe-xml"


def test_utf16_xml_without_a_dtd_still_parses() -> None:
    xml = """<?xml version="1.0" encoding="UTF-16"?>
<!-- A literal <!DOCTYPE in a comment is not a DTD declaration. -->
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body><w:p><w:r><w:t>safe</w:t></w:r></w:p></w:body>
</w:document>
"""
    source = _docx(replacements={"word/document.xml": xml.encode("utf-16")})

    assert loads(source).text == "safe"


def test_suspicious_compression_ratio_is_rejected() -> None:
    parts = {
        path.relative_to(FIXTURE).as_posix(): path.read_bytes()
        for path in FIXTURE.rglob("*")
        if path.is_file()
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
        archive.writestr(
            "word/opaque.bin",
            b"repeated payload " * 2048,
            compress_type=zipfile.ZIP_DEFLATED,
        )

    with pytest.raises(ParseError) as error:
        loads(output.getvalue(), limits=Limits(max_compression_ratio=2))

    assert error.value.code == "compression-ratio-exceeded"


@pytest.mark.parametrize(
    ("limits", "source", "code"),
    [
        (Limits(max_archive_bytes=10), _docx(), "archive-limit-exceeded"),
        (Limits(max_entries=2), _docx(), "entry-limit-exceeded"),
        (Limits(max_part_bytes=32), _docx(), "part-limit-exceeded"),
        (
            Limits(max_uncompressed_bytes=300),
            _docx(),
            "package-limit-exceeded",
        ),
    ],
)
def test_resource_limits_are_enforced(limits: Limits, source: bytes, code: str) -> None:
    with pytest.raises(ParseError) as error:
        loads(source, limits=limits)

    assert error.value.code == code


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_archive_bytes": 0},
        {"max_entries": -1},
        {"max_part_bytes": True},
    ],
)
def test_limits_must_be_positive_integers(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        Limits(**kwargs)


def test_non_bytes_input_and_unreadable_path_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(TypeError, match="data must be bytes"):
        loads("not bytes")  # type: ignore[arg-type]
    with pytest.raises(ParseError) as error:
        load(tmp_path / "missing.docx")
    assert error.value.code == "source-unreadable"


def test_external_relationship_is_preserved_but_never_resolved() -> None:
    document = loads(_docx())
    paragraph = document.blocks[1]
    assert isinstance(paragraph, Paragraph)
    link_run = next(run for run in paragraph.runs if run.hyperlink is not None)

    assert link_run.hyperlink == "https://example.test/path"
    assert document.text.endswith("A\tB")


def test_drawing_text_is_not_mistaken_for_paragraph_text() -> None:
    source = _docx(
        replacements={
            "word/document.xml": (
                b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
                b'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Visible</w:t>'
                b"<w:drawing><w:txbxContent><w:p><w:r><w:t>Hidden drawing</w:t>"
                b"</w:r></w:p></w:txbxContent></w:drawing></w:r></w:p>"
                b"</w:body></w:document>"
            )
        }
    )

    assert loads(source).text == "Visible"
