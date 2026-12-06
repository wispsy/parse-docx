"""Bounded parsing of the WordprocessingML subset used by common DOCX files."""

from __future__ import annotations

import io
import lzma
import posixpath
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from xml.parsers import expat

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE_DOCUMENT_REL = f"{_R}/officeDocument"
_NS = {"w": _W, "r": _R}
_QNAME = re.compile(r"^\{[^}]+\}(.+)$")


@dataclass(frozen=True, slots=True)
class Limits:
    """Resource bounds applied while reading an OPC ZIP package."""

    max_archive_bytes: int = 128 * 1024 * 1024
    max_uncompressed_bytes: int = 256 * 1024 * 1024
    max_part_bytes: int = 16 * 1024 * 1024
    max_entries: int = 4096
    max_compression_ratio: int = 200

    def __post_init__(self) -> None:
        for name in (
            "max_archive_bytes",
            "max_uncompressed_bytes",
            "max_part_bytes",
            "max_entries",
            "max_compression_ratio",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


class ParseError(ValueError):
    """A malformed DOCX package or an input that exceeds configured limits."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    underline: bool = False
    hyperlink: str | None = None
    source_part: str = "word/document.xml"


@dataclass(frozen=True, slots=True)
class Paragraph:
    runs: tuple[Run, ...]
    style: str | None = None
    heading_level: int | None = None
    num_id: int | None = None
    list_level: int = 0
    list_format: str | None = None
    list_text: str | None = None
    list_start: int = 1
    source_part: str = "word/document.xml"

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)


@dataclass(frozen=True, slots=True)
class TableCell:
    blocks: tuple[Block, ...]


@dataclass(frozen=True, slots=True)
class TableRow:
    cells: tuple[TableCell, ...]


@dataclass(frozen=True, slots=True)
class Table:
    rows: tuple[TableRow, ...]
    source_part: str = "word/document.xml"


type Block = Paragraph | Table


@dataclass(frozen=True, slots=True)
class HeaderFooter:
    kind: str
    blocks: tuple[Block, ...]
    source_part: str


@dataclass(frozen=True, slots=True)
class Note:
    id: int
    blocks: tuple[Block, ...]
    source_part: str


@dataclass(frozen=True, slots=True)
class Document:
    blocks: tuple[Block, ...]
    source_part: str
    headers: tuple[HeaderFooter, ...] = ()
    footers: tuple[HeaderFooter, ...] = ()
    footnotes: tuple[Note, ...] = ()
    endnotes: tuple[Note, ...] = ()

    @property
    def text(self) -> str:
        counters: dict[int, dict[int, int]] = {}
        return "\n".join(_block_text(block, counters) for block in self.blocks)


@dataclass(frozen=True, slots=True)
class _Relationship:
    rel_type: str
    target: str | None
    external: bool = False


def load(path: str | Path, *, limits: Limits | None = None) -> Document:
    """Read and parse a DOCX from a filesystem path."""
    if not isinstance(path, (str, Path)):
        raise TypeError("path must be str or pathlib.Path")
    bounds = limits or Limits()
    file_path = Path(path)
    try:
        if file_path.stat().st_size > bounds.max_archive_bytes:
            raise ParseError(
                "archive-limit-exceeded", "DOCX exceeds archive size limit"
            )
        with file_path.open("rb") as stream:
            data = stream.read(bounds.max_archive_bytes + 1)
    except ParseError:
        raise
    except OSError as error:
        raise ParseError(
            "source-unreadable", f"could not read DOCX: {error}"
        ) from error
    if len(data) > bounds.max_archive_bytes:
        raise ParseError("archive-limit-exceeded", "DOCX exceeds archive size limit")
    return loads(data, limits=bounds)


def loads(data: bytes, *, limits: Limits | None = None) -> Document:
    """Parse DOCX bytes into an immutable document model."""
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    bounds = limits or Limits()
    if len(data) > bounds.max_archive_bytes:
        raise ParseError("archive-limit-exceeded", "DOCX exceeds archive size limit")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (OSError, zipfile.BadZipFile, ValueError) as error:
        raise ParseError(
            "invalid-archive", f"not a valid DOCX ZIP package: {error}"
        ) from error
    with archive:
        return _PackageReader(archive, bounds).document()


parse = loads


class _PackageReader:
    def __init__(self, archive: zipfile.ZipFile, limits: Limits) -> None:
        self.archive = archive
        self.limits = limits
        self.infos: dict[str, zipfile.ZipInfo] = {}
        self.actual_uncompressed = 0
        infos = archive.infolist()
        if len(infos) > limits.max_entries:
            raise ParseError(
                "entry-limit-exceeded", "DOCX contains too many ZIP entries"
            )
        declared_total = 0
        for info in infos:
            name = info.filename
            _validate_entry_name(name)
            if name in self.infos:
                raise ParseError("duplicate-entry", f"duplicate ZIP entry: {name}")
            if info.flag_bits & 0x1:
                raise ParseError("encrypted-entry", f"encrypted ZIP entry: {name}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ParseError("invalid-entry", f"symbolic link ZIP entry: {name}")
            if info.file_size < 0 or info.compress_size < 0:
                raise ParseError("invalid-entry", f"invalid ZIP entry size: {name}")
            if info.file_size > limits.max_part_bytes:
                raise ParseError(
                    "part-limit-exceeded", f"ZIP entry exceeds part limit: {name}"
                )
            if info.file_size > 0 and (
                info.compress_size == 0
                or info.file_size > info.compress_size * limits.max_compression_ratio
            ):
                raise ParseError(
                    "compression-ratio-exceeded", f"suspicious ZIP entry: {name}"
                )
            declared_total += info.file_size
            if declared_total > limits.max_uncompressed_bytes:
                raise ParseError(
                    "package-limit-exceeded",
                    "DOCX exceeds total uncompressed package size limit",
                )
            self.infos[name] = info
        self._require("[Content_Types].xml")
        content_types = self._xml("[Content_Types].xml")
        if (
            content_types.tag
            != "{http://schemas.openxmlformats.org/package/2006/content-types}Types"
        ):
            raise ParseError("invalid-content-types", "invalid OPC content types part")

    def document(self) -> Document:
        root_rels = self._relationships("")
        document_part = next(
            (
                relation.target
                for relation in root_rels.values()
                if relation.rel_type == _OFFICE_DOCUMENT_REL
                and not relation.external
                and relation.target is not None
            ),
            None,
        )
        if document_part is None:
            raise ParseError(
                "missing-document", "package has no internal Word document part"
            )
        document_root = self._xml(document_part)
        body = document_root.find("w:body", _NS)
        if body is None:
            raise ParseError("missing-document-body", "Word document has no body")

        relations = self._relationships(document_part)
        styles = self._styles(relations)
        numbering = self._numbering(relations)
        blocks = self._blocks(body, document_part, relations, styles, numbering)
        headers: list[HeaderFooter] = []
        footers: list[HeaderFooter] = []
        seen_parts: set[str] = set()
        for section in body.iter(f"{{{_W}}}sectPr"):
            for reference in section:
                kind = _local_name(reference.tag)
                if kind not in {"headerReference", "footerReference"}:
                    continue
                relationship_id = reference.get(f"{{{_R}}}id")
                relationship = relations.get(relationship_id or "")
                if (
                    relationship is None
                    or relationship.external
                    or relationship.target is None
                ):
                    continue
                expected_type = "/header" if kind == "headerReference" else "/footer"
                if not relationship.rel_type.endswith(expected_type):
                    continue
                part = relationship.target
                if part in seen_parts:
                    continue
                seen_parts.add(part)
                section_root = self._xml(part)
                section_blocks = self._blocks(
                    section_root,
                    part,
                    self._relationships(part),
                    styles,
                    numbering,
                )
                item = HeaderFooter(
                    "header" if kind == "headerReference" else "footer",
                    section_blocks,
                    part,
                )
                (headers if item.kind == "header" else footers).append(item)

        return Document(
            blocks=blocks,
            source_part=document_part,
            headers=tuple(headers),
            footers=tuple(footers),
            footnotes=self._notes(relations, styles, numbering, "footnotes"),
            endnotes=self._notes(relations, styles, numbering, "endnotes"),
        )

    def _require(self, name: str) -> None:
        if name not in self.infos:
            raise ParseError(
                "missing-part", f"required package part is missing: {name}"
            )

    def _read(self, name: str) -> bytes:
        self._require(name)
        try:
            with self.archive.open(name) as part:
                data = part.read(self.limits.max_part_bytes + 1)
        except (
            OSError,
            RuntimeError,
            NotImplementedError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            lzma.LZMAError,
            zlib.error,
        ) as error:
            raise ParseError(
                "invalid-entry", f"could not read package part {name}: {error}"
            ) from error
        if len(data) > self.limits.max_part_bytes:
            raise ParseError(
                "part-limit-exceeded", f"ZIP entry exceeds part limit: {name}"
            )
        self.actual_uncompressed += len(data)
        if self.actual_uncompressed > self.limits.max_uncompressed_bytes:
            raise ParseError(
                "package-limit-exceeded",
                "DOCX exceeds total uncompressed package size limit",
            )
        return data

    def _xml(self, name: str) -> ET.Element:
        raw = self._read(name)
        _reject_xml_declarations(raw, name)
        try:
            return ET.fromstring(raw)
        except ET.ParseError as error:
            raise ParseError(
                "invalid-xml", f"invalid XML in {name}: {error}"
            ) from error

    def _relationships(self, source_part: str) -> dict[str, _Relationship]:
        rels_part = (
            posixpath.join(
                posixpath.dirname(source_part),
                "_rels",
                f"{posixpath.basename(source_part)}.rels",
            )
            if source_part
            else "_rels/.rels"
        )
        if rels_part not in self.infos:
            return {}
        root = self._xml(rels_part)
        if root.tag != f"{{{_PKG_REL}}}Relationships":
            raise ParseError(
                "invalid-relationships", f"invalid relationships part: {rels_part}"
            )
        relationships: dict[str, _Relationship] = {}
        for relationship in root:
            if relationship.tag != f"{{{_PKG_REL}}}Relationship":
                continue
            relationship_id = relationship.get("Id")
            rel_type = relationship.get("Type", "")
            target = relationship.get("Target", "")
            if not relationship_id:
                raise ParseError(
                    "invalid-relationship", f"relationship without Id in {rels_part}"
                )
            if relationship_id in relationships:
                raise ParseError(
                    "duplicate-relationship",
                    f"duplicate relationship Id in {rels_part}",
                )
            is_external = relationship.get("TargetMode") == "External"
            relationships[relationship_id] = _Relationship(
                rel_type,
                target if is_external else _resolve_target(source_part, target),
                is_external,
            )
        return relationships

    def _styles(
        self, relationships: dict[str, _Relationship]
    ) -> dict[str, tuple[str, str | None]]:
        part = self._related_part(relationships, "/styles")
        if part is None:
            return {}
        root = self._xml(part)
        styles: dict[str, tuple[str, str | None]] = {}
        for style in root.findall("w:style", _NS):
            style_id = style.get(f"{{{_W}}}styleId")
            if not style_id:
                continue
            name = style.find("w:name", _NS)
            based_on = style.find("w:basedOn", _NS)
            styles[style_id] = (
                name.get(f"{{{_W}}}val", style_id) if name is not None else style_id,
                based_on.get(f"{{{_W}}}val") if based_on is not None else None,
            )
        return styles

    def _numbering(
        self, relationships: dict[str, _Relationship]
    ) -> dict[int, dict[int, tuple[str, str, int]]]:
        part = self._related_part(relationships, "/numbering")
        if part is None:
            return {}
        root = self._xml(part)
        abstract: dict[int, dict[int, tuple[str, str, int]]] = {}
        for item in root.findall("w:abstractNum", _NS):
            abstract_id = _int_attr(item, "abstractNumId")
            if abstract_id is None:
                continue
            levels: dict[int, tuple[str, str, int]] = {}
            for level in item.findall("w:lvl", _NS):
                level_index = _int_attr(level, "ilvl")
                if level_index is None or not 0 <= level_index <= 8:
                    continue
                number_format = level.find("w:numFmt", _NS)
                level_text = level.find("w:lvlText", _NS)
                start = level.find("w:start", _NS)
                start_value = _int_value(
                    start.get(f"{{{_W}}}val") if start is not None else None,
                    1,
                )
                levels[level_index] = (
                    number_format.get(f"{{{_W}}}val", "decimal")
                    if number_format is not None
                    else "decimal",
                    level_text.get(f"{{{_W}}}val", "%1.")
                    if level_text is not None
                    else "%1.",
                    1 if start_value is None else start_value,
                )
            abstract[abstract_id] = levels
        result: dict[int, dict[int, tuple[str, str, int]]] = {}
        for item in root.findall("w:num", _NS):
            number_id = _int_attr(item, "numId")
            abstract_num = item.find("w:abstractNumId", _NS)
            abstract_id = (
                _int_value(abstract_num.get(f"{{{_W}}}val"), -1)
                if abstract_num is not None
                else -1
            )
            if number_id is not None and abstract_id in abstract:
                result[number_id] = abstract[abstract_id]
        return result

    def _related_part(
        self, relationships: dict[str, _Relationship], suffix: str
    ) -> str | None:
        for relation in relationships.values():
            if (
                relation.rel_type.endswith(suffix)
                and not relation.external
                and relation.target in self.infos
            ):
                return relation.target
        return None

    def _blocks(
        self,
        root: ET.Element,
        part: str,
        relationships: dict[str, _Relationship],
        styles: dict[str, tuple[str, str | None]],
        numbering: dict[int, dict[int, tuple[str, str, int]]],
    ) -> tuple[Block, ...]:
        container = root.find("w:body", _NS)
        if container is None:
            container = root
        output: list[Block] = []
        for child in container:
            if child.tag == f"{{{_W}}}p":
                output.append(
                    self._paragraph(child, part, relationships, styles, numbering)
                )
            elif child.tag == f"{{{_W}}}tbl":
                output.append(
                    self._table(child, part, relationships, styles, numbering)
                )
        return tuple(output)

    def _paragraph(
        self,
        element: ET.Element,
        part: str,
        relationships: dict[str, _Relationship],
        styles: dict[str, tuple[str, str | None]],
        numbering: dict[int, dict[int, tuple[str, str, int]]],
    ) -> Paragraph:
        properties = element.find("w:pPr", _NS)
        style_id: str | None = None
        num_id: int | None = None
        list_level = 0
        outline_level: int | None = None
        if properties is not None:
            style = properties.find("w:pStyle", _NS)
            style_id = style.get(f"{{{_W}}}val") if style is not None else None
            num_properties = properties.find("w:numPr", _NS)
            if num_properties is not None:
                num_id = _int_value(_child_value(num_properties, "numId"), None)
                list_level = _int_value(_child_value(num_properties, "ilvl"), 0) or 0
            outline_level = _int_value(_child_value(properties, "outlineLvl"), None)
        style_name = _style_name(style_id, styles)
        heading_level = _heading_level(style_id, style_name, outline_level, styles)
        list_data = (
            numbering.get(num_id or -1, {}).get(list_level)
            if num_id is not None
            else None
        )
        runs: list[Run] = []
        self._inline_runs(element, part, relationships, runs)
        return Paragraph(
            runs=tuple(runs),
            style=style_name,
            heading_level=heading_level,
            num_id=num_id if list_data is not None else None,
            list_level=list_level,
            list_format=list_data[0] if list_data else None,
            list_text=list_data[1] if list_data else None,
            list_start=list_data[2] if list_data else 1,
            source_part=part,
        )

    def _inline_runs(
        self,
        parent: ET.Element,
        part: str,
        relationships: dict[str, _Relationship],
        output: list[Run],
        hyperlink: str | None = None,
    ) -> None:
        for child in parent:
            name = _local_name(child.tag)
            if name in {"pPr", "del", "moveFrom", "instrText", "delText"}:
                continue
            if name == "hyperlink":
                relation_id = child.get(f"{{{_R}}}id")
                relation = relationships.get(relation_id or "")
                target = relation.target if relation is not None else None
                if target is None:
                    anchor = child.get(f"{{{_W}}}anchor")
                    target = f"#{anchor}" if anchor else None
                self._inline_runs(child, part, relationships, output, target)
            elif name == "r":
                properties = child.find("w:rPr", _NS)
                text = _run_text(child)
                if text:
                    output.append(
                        Run(
                            text,
                            _toggle_property(properties, "b"),
                            _toggle_property(properties, "i"),
                            _toggle_property(properties, "u"),
                            hyperlink,
                            part,
                        )
                    )
            elif name in {"smartTag", "sdt", "sdtContent", "customXml", "fldSimple"}:
                self._inline_runs(child, part, relationships, output, hyperlink)

    def _table(
        self,
        element: ET.Element,
        part: str,
        relationships: dict[str, _Relationship],
        styles: dict[str, tuple[str, str | None]],
        numbering: dict[int, dict[int, tuple[str, str, int]]],
    ) -> Table:
        rows: list[TableRow] = []
        for row in element.findall("w:tr", _NS):
            cells: list[TableCell] = []
            for cell in row.findall("w:tc", _NS):
                cells.append(
                    TableCell(
                        self._blocks(cell, part, relationships, styles, numbering)
                    )
                )
            rows.append(TableRow(tuple(cells)))
        return Table(tuple(rows), part)

    def _notes(
        self,
        relationships: dict[str, _Relationship],
        styles: dict[str, tuple[str, str | None]],
        numbering: dict[int, dict[int, tuple[str, str, int]]],
        kind: str,
    ) -> tuple[Note, ...]:
        part = self._related_part(relationships, f"/{kind}")
        if part is None:
            return ()
        root = self._xml(part)
        part_relations = self._relationships(part)
        output: list[Note] = []
        note_tag = "footnote" if kind == "footnotes" else "endnote"
        for note in root:
            if _local_name(note.tag) != note_tag:
                continue
            note_id = _int_attr(note, "id")
            if note_id is None or note_id < 0:
                continue
            output.append(
                Note(
                    note_id,
                    self._blocks(note, part, part_relations, styles, numbering),
                    part,
                )
            )
        return tuple(output)


def _reject_xml_declarations(raw: bytes, part_name: str) -> None:
    parser = expat.ParserCreate()

    def reject(*_args: object) -> None:
        raise ParseError(
            "unsafe-xml",
            f"DTD and entity declarations are not allowed: {part_name}",
        )

    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(raw, True)
    except ParseError:
        raise
    except expat.ExpatError:
        # ElementTree below provides the public malformed-XML error.
        return


def _validate_entry_name(name: str) -> None:
    if (
        not name
        or "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or any(piece in {"", ".", ".."} for piece in name.rstrip("/").split("/"))
        or (len(name) >= 2 and name[1] == ":")
    ):
        raise ParseError("invalid-entry-name", f"unsafe ZIP entry name: {name!r}")


def _resolve_target(source_part: str, target: str) -> str:
    if (
        not target
        or "\\" in target
        or "\x00" in target
        or "?" in target
        or "#" in target
    ):
        raise ParseError(
            "invalid-relationship", f"invalid internal relationship target: {target!r}"
        )
    try:
        decoded = unquote(target, errors="strict")
    except UnicodeDecodeError as error:
        raise ParseError(
            "invalid-relationship", f"invalid encoded relationship target: {target!r}"
        ) from error
    if "\\" in decoded or "\x00" in decoded or decoded.startswith("//"):
        raise ParseError(
            "invalid-relationship", f"invalid internal relationship target: {target!r}"
        )
    if decoded.startswith("/"):
        joined = decoded.lstrip("/")
    else:
        joined = posixpath.join(posixpath.dirname(source_part), decoded)
    normalized = posixpath.normpath(joined)
    if normalized in {"", ".", ".."} or normalized.startswith("../"):
        raise ParseError(
            "invalid-relationship", f"relationship escapes package root: {target!r}"
        )
    _validate_entry_name(normalized)
    return normalized


def _local_name(tag: str) -> str:
    match = _QNAME.match(tag)
    return match.group(1) if match else tag


def _int_attr(element: ET.Element, local: str) -> int | None:
    return _int_value(element.get(f"{{{_W}}}{local}"), None)


def _int_value(value: str | None, default: int | None) -> int | None:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _child_value(parent: ET.Element, local: str) -> str | None:
    child = parent.find(f"w:{local}", _NS)
    return child.get(f"{{{_W}}}val") if child is not None else None


def _style_name(
    style_id: str | None, styles: dict[str, tuple[str, str | None]]
) -> str | None:
    if style_id is None:
        return None
    return styles.get(style_id, (style_id, None))[0]


def _heading_level(
    style_id: str | None,
    style_name: str | None,
    outline_level: int | None,
    styles: dict[str, tuple[str, str | None]],
) -> int | None:
    if outline_level is not None and 0 <= outline_level <= 8:
        return outline_level + 1
    current = style_id
    seen: set[str] = set()
    while current is not None and current not in seen:
        seen.add(current)
        name, based_on = styles.get(current, (current, None))
        for candidate in (name, current):
            match = re.fullmatch(r"heading\s*([1-9])", candidate, re.IGNORECASE)
            if match:
                return int(match.group(1))
        current = based_on
    if style_name:
        match = re.fullmatch(r"heading\s*([1-9])", style_name, re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def _toggle_property(properties: ET.Element | None, name: str) -> bool:
    if properties is None:
        return False
    element = properties.find(f"w:{name}", _NS)
    if element is None:
        return False
    return element.get(f"{{{_W}}}val", "true").lower() not in {
        "0",
        "false",
        "off",
        "none",
    }


def _run_text(run: ET.Element) -> str:
    output: list[str] = []

    def collect(parent: ET.Element) -> None:
        for node in parent:
            name = _local_name(node.tag)
            if name in {
                "drawing",
                "pict",
                "object",
                "txbxContent",
                "del",
                "delText",
                "instrText",
            }:
                continue
            if name == "t":
                if node.text:
                    output.append(node.text)
            elif name == "tab":
                output.append("\t")
            elif name in {"br", "cr"}:
                output.append("\n")
            elif name == "noBreakHyphen":
                output.append("\u2011")
            elif name == "softHyphen":
                output.append("\u00ad")
            else:
                collect(node)

    collect(run)
    return "".join(output)


def _block_text(block: Block, counters: dict[int, dict[int, int]]) -> str:
    if isinstance(block, Paragraph):
        text = block.text
        if block.num_id is None or block.list_format is None:
            return text
        levels = counters.setdefault(block.num_id, {})
        for deeper in tuple(levels):
            if deeper > block.list_level:
                del levels[deeper]
        levels[block.list_level] = (
            levels.get(block.list_level, block.list_start - 1) + 1
        )
        return f"{_list_marker(block, levels)} {text}".rstrip()
    rows: list[str] = []
    for row in block.rows:
        cells = [
            "\n".join(_block_text(child, counters) for child in cell.blocks)
            for cell in row.cells
        ]
        rows.append("\t".join(cells))
    return "\n".join(rows)


def _list_marker(paragraph: Paragraph, counters: dict[int, int]) -> str:
    if paragraph.list_format == "bullet":
        marker = paragraph.list_text or "•"
        return marker.replace("%1", "•")
    pattern = paragraph.list_text or "%1."

    def substitute(match: re.Match[str]) -> str:
        level = int(match.group(1)) - 1
        number = counters.get(
            level,
            paragraph.list_start if level == paragraph.list_level else 1,
        )
        number_format = (
            paragraph.list_format if level == paragraph.list_level else "decimal"
        )
        return _format_number(number, number_format)

    return re.sub(r"%([1-9])", substitute, pattern)


def _format_number(number: int, number_format: str) -> str:
    if number_format in {"lowerLetter", "upperLetter"}:
        value = number
        letters = ""
        while value > 0:
            value, remainder = divmod(value - 1, 26)
            letters = (
                chr((97 if number_format == "lowerLetter" else 65) + remainder)
                + letters
            )
        return letters or str(number)
    if number_format in {"lowerRoman", "upperRoman"}:
        values = (
            (1000, "M"),
            (900, "CM"),
            (500, "D"),
            (400, "CD"),
            (100, "C"),
            (90, "XC"),
            (50, "L"),
            (40, "XL"),
            (10, "X"),
            (9, "IX"),
            (5, "V"),
            (4, "IV"),
            (1, "I"),
        )
        remainder = number
        output = ""
        for value, numeral in values:
            count, remainder = divmod(remainder, value)
            output += numeral * count
        return output.lower() if number_format == "lowerRoman" else output
    return str(number)
