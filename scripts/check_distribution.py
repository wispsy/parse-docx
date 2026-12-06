"""Build and smoke-test the source and wheel distributions."""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path

NAME = "parse-docx"
WHEEL_NAME = "parse_docx"
VERSION = "0.1.0"


def _metadata_fields(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(("Name:", "Version:", "Requires-Dist:")):
            key, value = line.split(":", 1)
            fields[key] = value.strip()
    return fields


def _verify_metadata(metadata: str, artifact: Path) -> None:
    fields = _metadata_fields(metadata)
    if fields.get("Name") != NAME or fields.get("Version") != VERSION:
        raise SystemExit(f"{artifact.name} has unexpected package metadata: {fields}")
    if "Requires-Dist" in fields:
        raise SystemExit(f"{artifact.name} declares runtime dependencies")


def _minimal_docx() -> bytes:
    parts = {
        "[Content_Types].xml": (
            b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            b'<Default Extension="xml" ContentType="application/xml"/></Types>'
        ),
        "_rels/.rels": (
            b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            b'2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
        ),
        "word/document.xml": (
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
            b'2006/main"><w:body><w:p><w:r><w:t>installed</w:t></w:r></w:p>'
            b"</w:body></w:document>"
        ),
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return output.getvalue()


def main() -> None:
    argument_parser = argparse.ArgumentParser(description=__doc__)
    argument_parser.add_argument("--tag", default="")
    argument_parser.add_argument("--output-dir", required=True, type=Path)
    args = argument_parser.parse_args()
    if args.tag and args.tag != f"v{VERSION}":
        raise SystemExit(
            f"release tag {args.tag!r} does not match package version v{VERSION}"
        )

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["uv", "build", "--out-dir", str(output_dir)], check=True)
    wheels = sorted(output_dir.glob(f"{WHEEL_NAME}-*.whl"))
    sdists = sorted(output_dir.glob(f"{WHEEL_NAME}-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise SystemExit(f"expected exactly one {NAME} wheel and source distribution")

    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as archive:
        members = archive.namelist()
        package_metadata = next(
            (member for member in members if member.endswith(".dist-info/METADATA")),
            None,
        )
        if (
            f"{WHEEL_NAME}/__init__.py" not in members
            or f"{WHEEL_NAME}/py.typed" not in members
            or package_metadata is None
        ):
            raise SystemExit(f"{wheel.name} is missing the package or wheel metadata")
        _verify_metadata(archive.read(package_metadata).decode("utf-8"), wheel)

    sdist = sdists[0]
    with tarfile.open(sdist, "r:gz") as archive:
        members = archive.getnames()
        package_source = next(
            (
                member
                for member in members
                if member.endswith(f"/src/{WHEEL_NAME}/__init__.py")
            ),
            None,
        )
        package_metadata = next(
            (member for member in members if member.endswith("/PKG-INFO")),
            None,
        )
        if package_source is None or package_metadata is None:
            raise SystemExit(f"{sdist.name} is missing the package or source metadata")
        metadata_file = archive.extractfile(package_metadata)
        if metadata_file is None:
            raise SystemExit(f"{sdist.name} has unreadable source metadata")
        _verify_metadata(metadata_file.read().decode("utf-8"), sdist)

    with tempfile.TemporaryDirectory(prefix="parse-docx-install-") as directory:
        environment = Path(directory) / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-deps",
                str(wheel),
            ],
            check=True,
        )
        smoke = (
            "from parse_docx import loads; "
            f"assert loads({_minimal_docx()!r}).text == 'installed'"
        )
        subprocess.run([str(python), "-c", smoke], check=True)

    print(f"Verified {sdist.name} and {wheel.name}")


if __name__ == "__main__":
    main()
