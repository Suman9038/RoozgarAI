import asyncio
import io
import re
from abc import ABC, abstractmethod
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.core.exceptions import DocumentParseError, UnsupportedFileType
from app.core.logger import logger

MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_PDF_PAGES = 30
MAX_OUTPUT_CHARS = 15_000  # Keep extracted prompt context token-bounded


class BaseDocumentParser(ABC):
    """Abstract base strategy for document text extractors."""

    magic_prefix: bytes = b""

    def validate_signature(self, content: bytes) -> None:
        if self.magic_prefix and not content.startswith(self.magic_prefix):
            raise DocumentParseError("File content does not match its declared format.")

    @abstractmethod
    def extract_text(self, content: bytes) -> str:
        """Extract raw text from document bytes."""

    @staticmethod
    def clean_text(raw_text: str) -> str:
        """Normalize line breaks and strip excessive whitespace to save LLM tokens."""
        normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in normalized.split("\n")]
        collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if len(collapsed) > MAX_OUTPUT_CHARS:
            return collapsed[:MAX_OUTPUT_CHARS].rstrip()
        return collapsed


class PdfDocumentParser(BaseDocumentParser):
    """PDF text extraction strategy using pypdf."""

    magic_prefix = b"%PDF-"

    def extract_text(self, content: bytes) -> str:
        self.validate_signature(content)
        reader = PdfReader(io.BytesIO(content))

        if reader.is_encrypted:
            raise DocumentParseError("Encrypted PDFs are not supported. Please upload an unlocked PDF.")

        pages = reader.pages[:MAX_PDF_PAGES]
        chunks = [page.extract_text() or "" for page in pages]
        return self.clean_text("\n\n".join(chunks))


class DocxDocumentParser(BaseDocumentParser):
    """DOCX text extraction strategy (paragraphs + tables) using python-docx."""

    magic_prefix = b"PK\x03\x04"

    def extract_text(self, content: bytes) -> str:
        self.validate_signature(content)
        doc = Document(io.BytesIO(content))

        blocks: list[str] = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_cells:
                    # Preserve column order while collapsing merged duplicate cells in a row
                    unique_cells = list(dict.fromkeys(row_cells))
                    blocks.append(" | ".join(unique_cells))

        return self.clean_text("\n".join(blocks))


class DocumentParserService:
    """Facade for validating and asynchronously extracting text from PDF/DOCX uploads."""

    _PARSERS: dict[str, BaseDocumentParser] = {
        ".pdf": PdfDocumentParser(),
        ".docx": DocxDocumentParser(),
    }

    @classmethod
    def get_parser(cls, filename: str) -> BaseDocumentParser:
        ext = Path(filename).suffix.lower()
        parser = cls._PARSERS.get(ext)
        if parser is None:
            raise UnsupportedFileType(f"Unsupported extension '{ext or 'none'}'. Allowed: .pdf, .docx")
        return parser

    def parse_sync(self, filename: str, content: bytes) -> str:
        if not content:
            raise DocumentParseError("Uploaded file is empty.")
        if len(content) > MAX_FILE_SIZE_BYTES:
            raise DocumentParseError("File exceeds the 5 MB size limit.")

        parser = self.get_parser(filename)
        try:
            text = parser.extract_text(content)
        except DocumentParseError:
            raise
        except Exception as exc:
            logger.error(f"Failed parsing document '{filename}': {exc}")
            raise DocumentParseError("Unable to read uploaded document. Ensure the file is not corrupted.") from exc

        if not text:
            raise DocumentParseError("No readable text found in document (scanned image PDFs are not supported).")
        return text

    async def parse(self, filename: str, content: bytes) -> str:
        """Non-blocking async wrapper for FastAPI routes/services."""
        return await asyncio.to_thread(self.parse_sync, filename, content)


parser_service = DocumentParserService()
