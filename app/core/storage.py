import asyncio
import io
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from appwrite.client import Client
from appwrite.exception import AppwriteException
from appwrite.input_file import InputFile
from appwrite.services.storage import Storage
from PIL import Image, ImageOps
from pypdf import PdfReader, PdfWriter

from app.core.config import settings
from app.core.exceptions import StorageError, UnsupportedFileType
from app.core.logger import logger

StorageCategory = Literal["banners", "social", "logos", "docs"]

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB pre-compression guard
MAX_IMAGE_DIM = 1200  # Keep assets compact for 2 GB Appwrite free tier
WEBP_QUALITY = 78

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_DOC_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@dataclass(frozen=True)
class StoredFile:
    file_id: str
    file_name: str
    category: str
    mime_type: str
    original_size: int
    stored_size: int
    view_url: str


def _compress_image_to_webp(content: bytes) -> tuple[bytes, str, str]:
    """Resize oversized images and encode as WebP to save 70-90% bucket space."""
    with Image.open(io.BytesIO(content)) as img:
        img = ImageOps.exif_transpose(img)
        if img.width > MAX_IMAGE_DIM or img.height > MAX_IMAGE_DIM:
            img.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")

        out = io.BytesIO()
        img.save(out, format="WEBP", quality=WEBP_QUALITY, method=6)
        return out.getvalue(), ".webp", "image/webp"


def _compress_pdf(content: bytes) -> bytes:
    """Losslessly compress PDF content streams; returns original if not smaller."""
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            return content
        writer = PdfWriter()
        for page in reader.pages:
            page.compress_content_streams()
            writer.add_page(page)
        writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        out = io.BytesIO()
        writer.write(out)
        compressed = out.getvalue()
        return compressed if len(compressed) < len(content) else content
    except Exception:
        return content


def _compress_docx(content: bytes) -> bytes:
    """Re-deflate DOCX ZIP container at level 9; returns original if not smaller."""
    try:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(content), "r") as src, zipfile.ZipFile(
            out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as dst:
            for item in src.infolist():
                dst.writestr(item, src.read(item.filename))
        compressed = out.getvalue()
        return compressed if len(compressed) < len(content) else content
    except Exception:
        return content


def optimize_for_storage(filename: str, content: bytes) -> tuple[bytes, str, str]:
    """Validate and convert/compress uploads into compact formats before Appwrite upload."""
    if not content:
        raise StorageError("Cannot upload an empty file.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise StorageError("File exceeds the 5 MB upload limit.")

    ext = Path(filename).suffix.lower()
    if ext in _IMAGE_EXTS:
        try:
            return _compress_image_to_webp(content)
        except Exception as exc:
            raise StorageError("Invalid or corrupted image file.") from exc
    if ext == ".pdf":
        return _compress_pdf(content), ".pdf", _DOC_MIME[".pdf"]
    if ext == ".docx":
        return _compress_docx(content), ".docx", _DOC_MIME[".docx"]

    raise UnsupportedFileType(f"Unsupported extension '{ext or 'none'}' for storage.")


_SECONDARY_CATEGORIES: frozenset[str] = frozenset({"docs", "logos"})
_SECONDARY_PREFIXES: tuple[str, ...] = ("docs_", "logos_")


@dataclass(frozen=True)
class _BucketTarget:
    endpoint: str
    project_id: str
    api_key: str
    bucket_id: str


class AppwriteStorageService:
    """Async wrapper over Appwrite Storage supporting dual-project routing (banners/social vs docs/logos)."""

    def __init__(self) -> None:
        self._primary = _BucketTarget(
            endpoint=settings.APPWRITE_ENDPOINT.rstrip("/"),
            project_id=settings.APPWRITE_PROJECT_ID,
            api_key=settings.APPWRITE_API_KEY,
            bucket_id=settings.APPWRITE_BUCKET_ID,
        )
        sec_vals = (
            settings.APPWRITE_ENDPOINT_2.strip().rstrip("/"),
            settings.APPWRITE_PROJECT_ID_2.strip(),
            settings.APPWRITE_API_KEY_2.strip(),
            settings.APPWRITE_BUCKET_ID_2.strip(),
        )
        if any(sec_vals) and not all(sec_vals):
            raise StorageError(
                "Incomplete secondary Appwrite config: set all of APPWRITE_PROJECT_ID_2, "
                "APPWRITE_ENDPOINT_2, APPWRITE_API_KEY_2, and APPWRITE_BUCKET_ID_2."
            )
        self._secondary: _BucketTarget | None = _BucketTarget(*sec_vals) if all(sec_vals) else None

    def _target_for_category(self, category: StorageCategory) -> _BucketTarget:
        if category in _SECONDARY_CATEGORIES and self._secondary is not None:
            return self._secondary
        return self._primary

    def _target_for_file_id(self, file_id: str) -> _BucketTarget:
        if file_id.startswith(_SECONDARY_PREFIXES) and self._secondary is not None:
            return self._secondary
        return self._primary

    def _get_storage(self, target: _BucketTarget) -> Storage:
        client = Client()
        client.set_endpoint(target.endpoint)
        client.set_project(target.project_id)
        client.set_key(target.api_key)
        return Storage(client)

    def build_view_url(self, file_id: str) -> str:
        target = self._target_for_file_id(file_id)
        return f"{target.endpoint}/storage/buckets/{target.bucket_id}/files/{file_id}/view?project={target.project_id}"

    def _upload_sync(
        self,
        file_id: str,
        stored_name: str,
        optimized: bytes,
        mime_type: str,
        category: StorageCategory,
    ) -> str:
        target = self._target_for_category(category)
        try:
            created = self._get_storage(target).create_file(
                bucket_id=target.bucket_id,
                file_id=file_id,
                file=InputFile.from_bytes(optimized, stored_name, mime_type),
                folder=category,
            )
            return created.id
        except AppwriteException as exc:
            logger.error(f"Appwrite upload failed ({exc.code}): {exc.message}")
            raise StorageError(f"Appwrite upload failed: {exc.message}") from exc

    async def upload_file(
        self,
        filename: str,
        content: bytes,
        category: StorageCategory = "docs",
    ) -> StoredFile:
        """Compress payload into compact format and upload to the category's Appwrite bucket."""
        optimized, final_ext, mime_type = await asyncio.to_thread(optimize_for_storage, filename, content)

        file_id = f"{category}_{uuid.uuid4().hex[:20]}"
        stored_name = f"{file_id}{final_ext}"
        uploaded_id = await asyncio.to_thread(
            self._upload_sync, file_id, stored_name, optimized, mime_type, category
        )

        return StoredFile(
            file_id=uploaded_id,
            file_name=stored_name,
            category=category,
            mime_type=mime_type,
            original_size=len(content),
            stored_size=len(optimized),
            view_url=self.build_view_url(uploaded_id),
        )

    def _download_sync(self, file_id: str) -> bytes:
        target = self._target_for_file_id(file_id)
        try:
            return self._get_storage(target).get_file_view(bucket_id=target.bucket_id, file_id=file_id)
        except AppwriteException as exc:
            logger.error(f"Appwrite download failed for {file_id} ({exc.code}): {exc.message}")
            raise StorageError(f"Failed to fetch file '{file_id}': {exc.message}") from exc

    async def download_file(self, file_id: str) -> bytes:
        return await asyncio.to_thread(self._download_sync, file_id)

    def _delete_sync(self, file_id: str) -> None:
        target = self._target_for_file_id(file_id)
        try:
            self._get_storage(target).delete_file(bucket_id=target.bucket_id, file_id=file_id)
        except AppwriteException as exc:
            if exc.code == 404:
                return
            logger.error(f"Appwrite delete failed for {file_id} ({exc.code}): {exc.message}")
            raise StorageError(f"Failed to delete file '{file_id}': {exc.message}") from exc

    async def delete_file(self, file_id: str) -> None:
        await asyncio.to_thread(self._delete_sync, file_id)


storage_service = AppwriteStorageService()
