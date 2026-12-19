<table>
  <tr>
    <td valign="middle">
      <img src="https://raw.githubusercontent.com/wispsy/parse-docx/main/docs/assets/parse-docx-avatar.png" width="75" alt="parse-docx mark" />
    </td>
    <td valign="middle">
      <h1>parse-docx</h1>
      <a href="https://github.com/wispsy/parse-docx/blob/main/docs/native-toolchain.md"><img src="https://img.shields.io/badge/CI%20%F0%9F%8D%91-private-blue" alt="CI 🍑 | private" /></a>
      <a href="https://pypi.org/project/parse-docx/"><img src="https://img.shields.io/pypi/v/parse-docx" alt="pypi | version" /></a>
      <a href="#quickstart"><img src="https://img.shields.io/badge/python-3.14%2B-blue" alt="python | 3.14+" /></a>
    </td>
  </tr>
</table>

`parse-docx` is a bounded, dependency-free DOCX parser for Python 3.14+.
It reads the Office Open XML package without executing or resolving document
content and returns an immutable, source-part-aware document model.

## Quickstart

```sh
python -m pip install parse-docx
```

Or in a compatible [Evok](https://github.com/wispsy/evok) project:

```sh
ev add parse-docx
ev install
```

```python
from parse_docx import load

document = load("report.docx")
print(document.text)

for block in document.blocks:
    print(block.source_part, block)
```

The model preserves paragraph and table order, run formatting, common heading
styles, basic list numbering, and inert hyperlink targets. Headers, footers,
footnotes, and endnotes are available separately. `Document.text` provides a
safe plain-text projection of the body.

See [supported features](https://github.com/wispsy/parse-docx/blob/main/docs/supported-features.md) and
[security boundaries](https://github.com/wispsy/parse-docx/blob/main/docs/security.md) for parsing details, limits, and
unsupported content.

For development and CI, see [verification](https://github.com/wispsy/parse-docx/blob/main/docs/native-toolchain.md).
