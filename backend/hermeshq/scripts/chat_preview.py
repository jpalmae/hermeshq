from __future__ import annotations

import io
import re
import sys
import zipfile
from pathlib import Path

LIMIT = 24000


def _document(data: bytes, suffix: str) -> str:
    if suffix == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            pages = [pdf[n].get_text() for n in range(min(12, len(pdf)))]
            if len(pdf) > 12:
                pages.append("…")
            return "\n\n".join(pages)
    if suffix in {".docx", ".pptx", ".xlsx"}:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if len(z.infolist()) > 2000 or sum(x.file_size for x in z.infolist()) > 48 * 1024**2:
                raise ValueError("Large archive")
        if suffix == ".xlsx":
            from openpyxl import load_workbook

            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
            lines = []
            for sheet in book.worksheets[:10]:
                lines.append(f"[{sheet.title}]")
                for row in sheet.iter_rows(max_row=201, max_col=40, values_only=True):
                    line = "\t".join("" if v is None else str(v) for v in row).rstrip()
                    if line:
                        lines.append(line)
            book.close()
            return "\n".join(lines)
        if suffix == ".docx":
            from docx import Document

            doc = Document(io.BytesIO(data))
            lines = [p.text for p in doc.paragraphs[:1000]]
            tables = doc.tables
        else:
            from pptx import Presentation

            slides = Presentation(io.BytesIO(data)).slides
            lines = []
            tables = []
            for i, slide in enumerate(slides, 1):
                lines.append(f"\n[{i}]")
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        lines.append(shape.text)
                    if shape.has_table:
                        tables.append(shape.table)
                if i >= 60:
                    break
        for table in tables[:40]:
            for row in table.rows:
                lines.append("\t".join(c.text for c in row.cells))
        return "\n".join(lines)
    if suffix in {".png", ".webp", ".gif", ".jpg", ".jpeg", ".bmp"}:
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > 24000000:
                raise ValueError("Large image")
            image.thumbnail((2200, 2200))
            return pytesseract.image_to_string(image, lang="spa+eng", timeout=6)
    if suffix in {".txt", ".csv", ".md", ".json", ".xml", ".log"}:
        return data[: LIMIT * 4].decode("utf-8-sig", errors="replace")
    raise ValueError("Unsupported document")


def _thumbnail(data: bytes, suffix: str) -> bytes:
    if suffix == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            page = pdf[0]
            ratio = min(2, 1200 / max(page.rect.width, page.rect.height))
            return page.get_pixmap(matrix=pymupdf.Matrix(ratio, ratio)).tobytes("png")
    from PIL import Image, ImageOps

    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 40000000:
            raise ValueError("Large image")
        image.thumbnail((460, 320))
        out = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGBA").save(out, "PNG")
        return out.getvalue()


if __name__ == "__main__":
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (9, 10))
    ext = Path(sys.argv[1]).suffix.lower()
    content = sys.stdin.buffer.read(16 * 1024**2 + 1)
    if len(content) > 16 * 1024**2:
        sys.exit(1)
    if sys.argv[2] == "image":
        sys.stdout.buffer.write(_thumbnail(content, ext))
    else:
        text = re.sub(r"[\x00-\x08\x0b-\x1f]", " ", _document(content, ext)).strip()
        sys.stdout.buffer.write((text[:LIMIT] + ("…" if len(text) > LIMIT else "")).encode())
