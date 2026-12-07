import hashlib
import json
import re
import unicodedata

import pymupdf


MAX_BYTES = 8 * 1024 * 1024
MAX_CHARS = 65_000


class Problem(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def read_book(data: bytes, filename: str) -> dict:
    if len(data) > MAX_BYTES:
        raise Problem("File exceeds 8 MiB.", 413)
    blocks = []
    if data.lstrip().startswith(b"%PDF-"):
        try:
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass:
                    raise Problem("Upload an unlocked PDF.")
                if doc.page_count > 100:
                    raise Problem("The maximum PDF length is 100 pages.", 413)
                for page_num, page in enumerate(doc, 1):
                    texts = [b[4] for b in page.get_text("blocks", sort=True) if b[6] == 0 and b[4].strip()]
                    if not texts and page.get_images():
                        raise Problem(f"Page {page_num} contains only images. Apply OCR or upload UTF-8 text.")
                    blocks.extend((page_num, t) for t in texts)
        except Problem:
            raise
        except (RuntimeError, ValueError) as exc:
            raise Problem("Unable to parse the PDF.") from exc
    elif filename.lower().endswith(".txt"):
        try:
            value = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError as exc:
            raise Problem("The text must be UTF-8.") from exc
        for page_num, page in enumerate(value.split("\f"), 1):
            blocks.extend((page_num, p) for p in re.split(r"\n[ \t]*\n", page))
    else:
        raise Problem("Upload a text-based PDF or a UTF-8 .txt file.", 415)
    passages = []
    for page_num, raw in blocks:
        text = " ".join(unicodedata.normalize("NFC", raw).split())
        if text:
            passages.append({"id": f"P{len(passages) + 1:03d}", "page": page_num, "text": text})
    length = sum(len(p["text"]) for p in passages)
    if length < 40:
        raise Problem("Too little extractable text. Check the file or OCR.")
    if length > MAX_CHARS:
        raise Problem(f"The maximum source length is {MAX_CHARS} characters.", 413)
    digest = hashlib.sha256(json.dumps(passages, ensure_ascii=False).encode()).hexdigest()
    return {"filename": filename, "sha256": digest, "passages": passages}
