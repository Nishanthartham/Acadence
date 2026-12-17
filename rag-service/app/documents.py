import io
import zipfile
from pathlib import Path
from fastapi import HTTPException
from .config import settings
from functools import lru_cache


@lru_cache(maxsize=1)
def speech_model(path):
    if not path or not Path(path).is_dir():
        raise HTTPException(503, "Local audio model unavailable")
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise HTTPException(503, "Install faster-whisper for audio transcription") from None
    return WhisperModel(path, device="cpu", compute_type="int8", local_files_only=True)


def parse(data: bytes, filename: str):
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".pdf":
            import pymupdf

            with pymupdf.open(stream=data, filetype="pdf") as doc:
                if doc.is_encrypted or len(doc) > 1000:
                    raise ValueError("Encrypted or oversized document")
                pages = [(i + 1, p.get_text(sort=True)) for i, p in enumerate(doc)]
        elif suffix == ".pptx":
            from pptx import Presentation

            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(x.file_size for x in archive.infolist()) > 100 * 1024 * 1024:
                    raise ValueError("Expanded archive too large")
            presentation = Presentation(io.BytesIO(data))

            def shape_text(shapes):
                for shape in sorted(shapes, key=lambda s: (s.top or 0, s.left or 0)):
                    if shape.has_text_frame:
                        yield shape.text
                    elif shape.has_table:
                        for row in shape.table.rows:
                            yield " | ".join(cell.text for cell in row.cells)
                    elif hasattr(shape, "shapes"):
                        yield from shape_text(shape.shapes)

            pages = [
                (i + 1, "\n".join(shape_text(slide.shapes))) for i, slide in enumerate(presentation.slides)
            ]
        elif suffix in (".mp3", ".m4a", ".wav", ".ogg", ".flac"):
            segments, _ = speech_model(settings.whisper_model).transcribe(io.BytesIO(data))
            pages = [(1, "\n".join(f"{s.start:.1f}s {s.text.strip()}" for s in segments))]
        elif suffix in (".txt", ".md", ".html", ".htm", ".vtt", ".srt"):
            text = data.decode("utf-8-sig")
            if suffix in (".html", ".htm"):
                from bs4 import BeautifulSoup

                text = BeautifulSoup(text, "html.parser").get_text(" ", strip=True)
            pages = [(1, text)]
        elif suffix == ".docx":
            from xml.etree import ElementTree

            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if sum(x.file_size for x in archive.infolist()) > 100 * 1024 * 1024:
                    raise ValueError("Expanded archive too large")
                root = ElementTree.fromstring(archive.read("word/document.xml"))
                text = "\n".join(
                    "".join(p.itertext())
                    for p in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p")
                )
            pages = [(1, text)]
        else:
            raise HTTPException(415, "Unsupported document format")
        if not any(text.strip() for _, text in pages):
            raise ValueError("No text: OCR required for scanned documents")
        if sum(len(text) for _, text in pages) > 2_000_000:
            raise ValueError("Extracted text too large")
        return pages
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            422, "Could not extract searchable text. Scanned documents require OCR."
        ) from None


def chunks(pages, size=2400, overlap=400):
    # Character budget bounds multilingual text too; never join different pages/slides.
    if not 0 <= overlap < size:
        raise ValueError("Invalid overlap")
    result = []
    for page, text in pages:
        text = " ".join(text.split())
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):
                boundary = text.rfind(" ", start + size // 2, end)
                if boundary > start:
                    end = boundary
            result.append({"page": page, "content": text[start:end]})
            if end == len(text):
                break
            start = max(start + 1, end - overlap)
    if len(result) > 2000:
        raise HTTPException(422, "Document exceeds chunk limit")
    return result
