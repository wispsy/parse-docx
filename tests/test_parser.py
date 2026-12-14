from __future__ import annotations

import io

import zipfile

from pathlib import Path

import unittest
import tempfile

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


class Tests(unittest.TestCase):
    def test_loads_preserves_block_order_formatting_and_source_parts(self) -> None:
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

    def test_headers_footers_footnotes_and_endnotes_are_separate(self) -> None:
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

    def test_parse_alias_and_path_loader(self) -> None:
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = _docx()
        assert parse(source).text == loads(source).text
        path = tmp_path / "source.docx"
        path.write_bytes(source)
        assert load(path).text == loads(source).text
        assert load(str(path)).text == loads(source).text

    def test_invalid_or_unsafe_packages_fail_explicitly_1(self) -> None:
        source, code = (b'not a zip', 'invalid-archive')
        with self.assertRaises(ParseError) as error:
            loads(source)

        assert error.exception.code == code

    def test_invalid_or_unsafe_packages_fail_explicitly_2(self) -> None:
        source, code = (_docx(extra={'../outside.xml': b'ignored'}), 'invalid-entry-name')
        with self.assertRaises(ParseError) as error:
            loads(source)

        assert error.exception.code == code

    def test_invalid_or_unsafe_packages_fail_explicitly_3(self) -> None:
        source, code = (_docx(replacements={'word/document.xml': b'<!DOCTYPE w:document [<!ENTITY x "boom">]><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'}), 'unsafe-xml')
        with self.assertRaises(ParseError) as error:
            loads(source)

        assert error.exception.code == code

    def test_internal_relationship_cannot_escape_package_root(self) -> None:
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

        with self.assertRaises(ParseError) as error:
            loads(source)

        assert error.exception.code == "invalid-relationship"

    def test_utf16_dtd_and_entity_declarations_are_rejected(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-16"?>
    <!DOCTYPE w:document [<!ENTITY x "expanded">]>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:body>
    </w:document>
    """
        source = _docx(replacements={"word/document.xml": xml.encode("utf-16")})

        with self.assertRaises(ParseError) as error:
            loads(source)

        assert error.exception.code == "unsafe-xml"

    def test_utf16_xml_without_a_dtd_still_parses(self) -> None:
        xml = """<?xml version="1.0" encoding="UTF-16"?>
    <!-- A literal <!DOCTYPE in a comment is not a DTD declaration. -->
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body><w:p><w:r><w:t>safe</w:t></w:r></w:p></w:body>
    </w:document>
    """
        source = _docx(replacements={"word/document.xml": xml.encode("utf-16")})

        assert loads(source).text == "safe"

    def test_suspicious_compression_ratio_is_rejected(self) -> None:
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

        with self.assertRaises(ParseError) as error:
            loads(output.getvalue(), limits=Limits(max_compression_ratio=2))

        assert error.exception.code == "compression-ratio-exceeded"

    def test_resource_limits_are_enforced_1(self) -> None:
        limits, source, code = (Limits(max_archive_bytes=10), _docx(), 'archive-limit-exceeded')
        with self.assertRaises(ParseError) as error:
            loads(source, limits=limits)

        assert error.exception.code == code

    def test_resource_limits_are_enforced_2(self) -> None:
        limits, source, code = (Limits(max_entries=2), _docx(), 'entry-limit-exceeded')
        with self.assertRaises(ParseError) as error:
            loads(source, limits=limits)

        assert error.exception.code == code

    def test_resource_limits_are_enforced_3(self) -> None:
        limits, source, code = (Limits(max_part_bytes=32), _docx(), 'part-limit-exceeded')
        with self.assertRaises(ParseError) as error:
            loads(source, limits=limits)

        assert error.exception.code == code

    def test_resource_limits_are_enforced_4(self) -> None:
        limits, source, code = (Limits(max_uncompressed_bytes=300), _docx(), 'package-limit-exceeded')
        with self.assertRaises(ParseError) as error:
            loads(source, limits=limits)

        assert error.exception.code == code

    def test_limits_must_be_positive_integers_1(self) -> None:
        kwargs = {'max_archive_bytes': 0}
        with self.assertRaises(ValueError):
            Limits(**kwargs)

    def test_limits_must_be_positive_integers_2(self) -> None:
        kwargs = {'max_entries': -1}
        with self.assertRaises(ValueError):
            Limits(**kwargs)

    def test_limits_must_be_positive_integers_3(self) -> None:
        kwargs = {'max_part_bytes': True}
        with self.assertRaises(ValueError):
            Limits(**kwargs)

    def test_non_bytes_input_and_unreadable_path_are_rejected(self) -> None:
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.assertRaisesRegex(TypeError, "data must be bytes"):
            loads("not bytes")  # type: ignore[arg-type]
        with self.assertRaises(ParseError) as error:
            load(tmp_path / "missing.docx")
        assert error.exception.code == "source-unreadable"

    def test_external_relationship_is_preserved_but_never_resolved(self) -> None:
        document = loads(_docx())
        paragraph = document.blocks[1]
        assert isinstance(paragraph, Paragraph)
        link_run = next(run for run in paragraph.runs if run.hyperlink is not None)

        assert link_run.hyperlink == "https://example.test/path"
        assert document.text.endswith("A\tB")

    def test_drawing_text_is_not_mistaken_for_paragraph_text(self) -> None:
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
