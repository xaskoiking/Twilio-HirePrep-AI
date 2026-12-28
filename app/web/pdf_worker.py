"""Standalone subprocess PDF text extractor with strict memory cap (G2, G3, I2, I6).

Invoked via `python -m app.web.pdf_worker <max_pages> <max_chars>` with raw PDF bytes
on stdin, so it never imports FastAPI/NumPy/Google SDKs and starts with minimal RAM.
"""

import io
import json
import sys

PDF_WORKER_MEMORY_BYTES = 256 * 1024 * 1024  # 256 MB virtual address space cap (I2)


def main() -> None:
    try:
        import resource

        resource.setrlimit(
            resource.RLIMIT_AS, (PDF_WORKER_MEMORY_BYTES, PDF_WORKER_MEMORY_BYTES)
        )
    except Exception:
        pass

    max_pages = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    max_chars = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    raw_bytes = sys.stdin.buffer.read()

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            out = {"status": "error", "detail": "Could not read that PDF file."}
        elif len(reader.pages) > max_pages:
            out = {"status": "error", "detail": f"Keep PDF resumes to {max_pages} pages or fewer."}
        else:
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            combined = "\n\n".join(p for p in pages if p).strip()
            out = {"status": "ok", "text": combined[: max_chars + 1]}
    except Exception:
        out = {"status": "error", "detail": "Could not read that PDF file."}

    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
