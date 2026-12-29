"""Turn attached documents into plain text for the local model.

Word (.docx), Excel (.xlsx), PowerPoint (.pptx) and OpenDocument (.odt/.ods/.odp) files are ZIP
archives of XML, so they are read with the standard library. PDFs need the optional `pypdf`
package; without it the user gets a clear message. Nothing here touches the network.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from typing import Dict, List
from xml.etree import ElementTree as ET

DOCUMENT_EXTENSIONS = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".pdf"}
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024   # guards against zip bombs

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


class DocumentError(ValueError):
    pass


def extension(name: str) -> str:
    m = re.search(r"\.[A-Za-z0-9]+$", name or "")
    return m.group(0).lower() if m else ""


def _open_zip(data: bytes, name: str) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise DocumentError(f"{name} is not a valid {extension(name)} file")
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_BYTES:
        raise DocumentError(f"{name} expands to more than 200 MB and was not opened")
    return z


def _xml(z: zipfile.ZipFile, part: str) -> ET.Element:
    return ET.fromstring(z.read(part))


def _docx(z: zipfile.ZipFile) -> str:
    root = _xml(z, "word/document.xml")
    out: List[str] = []
    for block in root.iter():
        if block.tag == W + "p":
            text = "".join((t.text or "") if t.tag == W + "t" else "\t" if t.tag == W + "tab" else ""
                           for t in block.iter())
            out.append(text)
        elif block.tag == W + "tr":
            # Table rows: cells are separated with " | " (their paragraphs are still listed above).
            cells = ["".join(t.text or "" for t in tc.iter(W + "t")) for tc in block.iter(W + "tc")]
            out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]*", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return max(n - 1, 0)


def _xlsx(z: zipfile.ZipFile) -> str:
    shared: List[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in _xml(z, "xl/sharedStrings.xml").iter(S + "si"):
            shared.append("".join(t.text or "" for t in si.iter(S + "t")))
    wb = _xml(z, "xl/workbook.xml")
    names = [s.get("name") for s in wb.iter(S + "sheet")]
    sheets = sorted((n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
    out: List[str] = []
    for i, part in enumerate(sheets):
        out.append(f"## Sheet: {names[i] if i < len(names) else part}")
        for row in _xml(z, part).iter(S + "row"):
            cells: Dict[int, str] = {}
            for c in row.iter(S + "c"):
                v = c.find(S + "v")
                if c.get("t") == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(S + "t"))
                elif v is None:
                    continue
                elif c.get("t") == "s":
                    val = shared[int(v.text)] if v.text and int(v.text) < len(shared) else ""
                else:
                    val = v.text or ""
                cells[_col_index(c.get("r", "A"))] = val
            if cells:
                out.append(",".join(_csv(cells.get(k, "")) for k in range(max(cells) + 1)))
        out.append("")
    return "\n".join(out)


def _csv(v: str) -> str:
    return '"' + v.replace('"', '""') + '"' if any(ch in v for ch in ',"\n') else v


def _pptx(z: zipfile.ZipFile) -> str:
    slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml", n).group(1)))
    out: List[str] = []
    for i, part in enumerate(slides, 1):
        out.append(f"## Slide {i}")
        for p in _xml(z, part).iter(A + "p"):
            line = "".join(t.text or "" for t in p.iter(A + "t"))
            if line.strip():
                out.append(line)
        out.append("")
    return "\n".join(out)


def _odf(z: zipfile.ZipFile) -> str:
    root = _xml(z, "content.xml")
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    out = ["".join(el.itertext()) for el in root.iter() if el.tag in (text_ns + "p", text_ns + "h")]
    return "\n".join(out)


def _pdf(data: bytes, name: str) -> str:
    try:
        from pypdf import PdfReader  # optional dependency
        logging.getLogger("pypdf").setLevel(logging.ERROR)  # damaged files are reported to the user instead
    except ImportError:
        raise DocumentError(f"{name}: reading PDFs needs the pypdf package. Install it with "
                            "'python -m pip install pypdf' in Aperture's Python environment, or paste the text.")
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [f"## Page {i}\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages, 1)]
    except Exception as exc:  # pypdf raises many types for damaged files
        raise DocumentError(f"{name} could not be read as a PDF ({type(exc).__name__})")
    text = "\n\n".join(pages)
    if not re.sub(r"## Page \d+", "", text).strip():
        raise DocumentError(f"{name} has no selectable text (it may be a scan); Aperture cannot read images")
    return text


def extract_text(name: str, data: bytes) -> str:
    ext = extension(name)
    if ext not in DOCUMENT_EXTENSIONS:
        raise DocumentError(f"{name}: only text files and {', '.join(sorted(DOCUMENT_EXTENSIONS))} can be attached")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentError(f"{name} is larger than 20 MB")
    if ext == ".pdf":
        return _pdf(data, name)
    z = _open_zip(data, name)
    try:
        if ext == ".docx":
            return _docx(z)
        if ext == ".xlsx":
            return _xlsx(z)
        if ext == ".pptx":
            return _pptx(z)
        return _odf(z)
    except KeyError as exc:
        raise DocumentError(f"{name} is missing part of its contents ({exc})")
    except ET.ParseError:
        raise DocumentError(f"{name} contains damaged XML")
