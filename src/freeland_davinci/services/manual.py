"""Synchronise the Resolve reference manual from Blackmagic's official site.

The manual is deliberately cached outside this repository and remains subject to
Blackmagic Design's terms. This module never redistributes the manual.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import stat
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Iterator
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


LANDING_PAGE_URL = "https://www.blackmagicdesign.com/uk/welcome/en/W-DRE-03"
PRODUCT_ID = "W-DRE-03"
LANDING_PAGE_HOST = "www.blackmagicdesign.com"
DOCUMENTS_HOST = "documents.blackmagicdesign.com"
USER_AGENT = "freeland-davinci/0.2 (official-manual-sync)"
MAX_MANUAL_BYTES = 500 * 1024 * 1024
MAX_LANDING_PAGE_BYTES = 4 * 1024 * 1024
MAX_METADATA_BYTES = 8 * 1024
MAX_REDIRECTS = 5
SOCKET_TIMEOUT_SECONDS = 30
MAX_TRANSFER_SECONDS = 10 * 60
LOCK_TIMEOUT_SECONDS = 30
MANIFEST_NAME = "current.json"
LOCK_NAME = ".sync.lock"


class CacheValidationError(RuntimeError):
    """A cache entry is malformed or unsafe and must not be reused."""


@dataclass(frozen=True)
class ManualSyncResult:
    """The local result of synchronising the official manual."""

    path: Path
    source_url: str
    sha256: str
    downloaded: bool

    def to_dict(self) -> dict[str, str | bool]:
        return {
            "path": str(self.path),
            "source_url": self.source_url,
            "sha256": self.sha256,
            "downloaded": self.downloaded,
        }


def default_manual_cache_dir() -> Path:
    """Return a platform-appropriate cache directory without configuration."""
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Caches" / "freeland-davinci" / "manuals"
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "freeland-davinci" / "manuals"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "freeland-davinci" / "manuals"


def _validate_https_url(url: str, allowed_hosts: frozenset[str], purpose: str) -> None:
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError as exc:
        raise RuntimeError(f"Blackmagic's {purpose} URL is invalid.") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname not in allowed_hosts
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        raise RuntimeError(f"Blackmagic's {purpose} URL is not an allowed HTTPS endpoint.")


class OfficialRedirectHandler(HTTPRedirectHandler):
    """Reject redirects outside an explicit official host allow-list."""

    def __init__(self, allowed_hosts: frozenset[str]) -> None:
        super().__init__()
        self.allowed_hosts = allowed_hosts
        self.redirect_count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        self.redirect_count += 1
        if self.redirect_count > MAX_REDIRECTS:
            raise RuntimeError("Blackmagic's download exceeded the redirect safety limit.")
        _validate_https_url(urljoin(req.full_url, newurl), self.allowed_hosts, "redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request(url: str, allowed_hosts: frozenset[str]):
    """Open an official URL while validating its initial and redirect URLs."""
    _validate_https_url(url, allowed_hosts, "request")
    return build_opener(OfficialRedirectHandler(allowed_hosts)).open(
        Request(url, headers={"User-Agent": USER_AGENT}), timeout=SOCKET_TIMEOUT_SECONDS
    )


def official_manual_url(landing_page: bytes) -> str:
    """Extract Resolve's reference-manual URL from Blackmagic's product metadata."""
    page = landing_page.decode("utf-8", errors="replace")
    marker = f'"webId":"{PRODUCT_ID}"'
    marker_index = page.find(marker)
    if marker_index == -1:
        raise RuntimeError("Blackmagic's Resolve manual URL was not found on the official product page.")

    object_start = page.rfind("{", 0, marker_index)
    if object_start == -1:
        raise RuntimeError("Blackmagic's Resolve product metadata is malformed.")
    try:
        product, _ = json.JSONDecoder().raw_decode(page, object_start)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Blackmagic's Resolve product metadata is malformed.") from exc
    if not isinstance(product, dict) or product.get("webId") != PRODUCT_ID:
        raise RuntimeError("Blackmagic's Resolve product metadata is malformed.")
    manuals = product.get("manuals")
    manual_url = manuals.get("url") if isinstance(manuals, dict) else None
    if not isinstance(manual_url, str):
        raise RuntimeError("Blackmagic's Resolve manual URL was not found on the official product page.")
    parsed = urlparse(manual_url)
    if parsed.path.endswith("DaVinciResolveReferenceManual.pdf"):
        _validate_https_url(manual_url, frozenset({DOCUMENTS_HOST}), "manual")
        return manual_url
    raise RuntimeError("Blackmagic's product page returned an unexpected manual URL.")


def _content_length(response: object, maximum: int, label: str) -> None:
    headers = getattr(response, "headers", None)
    value = headers.get("Content-Length") if headers is not None else None
    if value is None:
        return
    try:
        length = int(value)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(f"The official {label} has an invalid Content-Length.") from exc
    if length < 0 or length > maximum:
        raise RuntimeError(f"The official {label} exceeds its safety limit.")


def _read_bounded(response: BinaryIO, maximum: int, label: str, deadline: float) -> bytes:
    """Read a small response without unbounded memory or time consumption."""
    _content_length(response, maximum, label)
    result = bytearray()
    while True:
        if time.monotonic() > deadline:
            raise RuntimeError(f"The official {label} exceeded the transfer time limit.")
        block = response.read(min(64 * 1024, maximum - len(result) + 1))
        if time.monotonic() > deadline:
            raise RuntimeError(f"The official {label} exceeded the transfer time limit.")
        if not block:
            return bytes(result)
        result.extend(block)
        if len(result) > maximum:
            raise RuntimeError(f"The official {label} exceeds its safety limit.")


def _prepare_cache_dir(cache_dir: Path) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(cache_dir, 0o700)


@contextmanager
def _open_cache_file(path: Path, maximum: int, label: str) -> Iterator[BinaryIO]:
    """Open one cache file safely, without following a post-check symlink swap."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise CacheValidationError(f"Cached {label} cannot be opened safely.") from exc
    try:
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > maximum:
            raise CacheValidationError(f"Cached {label} is not a safe regular file.")
        if os.name != "nt" and file_stat.st_uid != os.getuid():
            raise CacheValidationError(f"Cached {label} is not owned by the current user.")
        with os.fdopen(descriptor, "rb", closefd=True) as stream:
            descriptor = -1
            yield stream
    finally:
        if descriptor != -1:
            os.close(descriptor)


def _valid_cached_pdf_digest(path: Path, expected_digest: object) -> str | None:
    """Return a digest only after all cache-file integrity checks succeed."""
    if not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        return None
    try:
        digest = hashlib.sha256()
        total = 0
        trailing = bytearray()
        with _open_cache_file(path, MAX_MANUAL_BYTES, "manual") as stream:
            first_block = stream.read(8192)
            if not first_block.startswith(b"%PDF-"):
                return None
            for block in (first_block,):
                total += len(block)
                digest.update(block)
                trailing.extend(block[-2048:])
            while block := stream.read(1024 * 1024):
                total += len(block)
                if total > MAX_MANUAL_BYTES:
                    return None
                digest.update(block)
                trailing.extend(block[-2048:])
                del trailing[:-2048]
    except (CacheValidationError, OSError):
        return None
    if b"%%EOF" not in trailing:
        return None
    actual_digest = digest.hexdigest()
    return actual_digest if actual_digest == expected_digest else None


def _download_pdf(source_url: str, destination: Path) -> str:
    """Download a bounded PDF atomically, returning its SHA-256 digest."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = 0
    trailing = bytearray()
    deadline = time.monotonic() + MAX_TRANSFER_SECONDS

    with _request(source_url, frozenset({DOCUMENTS_HOST})) as response, NamedTemporaryFile(
        "wb", delete=False, dir=destination.parent, prefix=".manual-", suffix=".part"
    ) as temporary:
        temporary_path = Path(temporary.name)
        try:
            _validate_https_url(response.geturl(), frozenset({DOCUMENTS_HOST}), "manual")
            if not urlparse(response.geturl()).path.endswith("DaVinciResolveReferenceManual.pdf"):
                raise RuntimeError("Blackmagic's final manual URL is unexpected.")
            _content_length(response, MAX_MANUAL_BYTES, "manual")
            while True:
                if time.monotonic() > deadline:
                    raise RuntimeError("The official manual exceeded the transfer time limit.")
                block = response.read(1024 * 1024)
                if time.monotonic() > deadline:
                    raise RuntimeError("The official manual exceeded the transfer time limit.")
                if not block:
                    break
                if total == 0 and not block.startswith(b"%PDF-"):
                    raise RuntimeError("The official manual download did not return a PDF.")
                total += len(block)
                if total > MAX_MANUAL_BYTES:
                    raise RuntimeError("The official manual exceeds the 500 MiB safety limit.")
                digest.update(block)
                trailing.extend(block[-2048:])
                del trailing[:-2048]
                temporary.write(block)
            if total == 0 or b"%%EOF" not in trailing:
                raise RuntimeError("The official manual download is not a complete PDF.")
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

    os.chmod(temporary_path, 0o600)
    os.replace(temporary_path, destination)
    return digest.hexdigest()


def _read_manifest(metadata_path: Path) -> dict[str, str] | None:
    try:
        with _open_cache_file(metadata_path, MAX_METADATA_BYTES, "manifest") as stream:
            raw = stream.read(MAX_METADATA_BYTES + 1)
    except (CacheValidationError, OSError):
        return None
    if len(raw) > MAX_METADATA_BYTES:
        return None
    try:
        metadata = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(metadata, dict):
        return None
    source_url = metadata.get("source_url")
    digest = metadata.get("sha256")
    filename = metadata.get("filename")
    if not all(isinstance(value, str) for value in (source_url, digest, filename)):
        return None
    if filename != f"DaVinciResolveReferenceManual-{digest}.pdf":
        return None
    return {"source_url": source_url, "sha256": digest, "filename": filename}


def _write_manifest(metadata_path: Path, source_url: str, digest: str, filename: str) -> None:
    """Atomically publish a manifest pointing to one immutable cache entry."""
    payload = json.dumps(
        {"source_url": source_url, "sha256": digest, "filename": filename}, indent=2
    ) + "\n"
    with NamedTemporaryFile("w", delete=False, dir=metadata_path.parent, prefix=".manual-", suffix=".json") as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(payload)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
    os.chmod(temporary_path, 0o600)
    os.replace(temporary_path, metadata_path)


@contextmanager
def _cache_lock(cache_dir: Path) -> Iterator[None]:
    """Serialize explicit sync requests so the manifest is not raced locally."""
    lock_path = cache_dir / LOCK_NAME
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    descriptor: int | None = None
    while descriptor is None:
        try:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            descriptor = os.open(lock_path, flags, 0o600)
        except FileExistsError:
            if time.monotonic() > deadline:
                raise RuntimeError("Another manual sync is still running; try again later.")
            time.sleep(0.1)
    try:
        yield
    finally:
        os.close(descriptor)
        lock_path.unlink(missing_ok=True)


def sync_official_manual(cache_dir: Path | None = None) -> ManualSyncResult:
    """Discover and cache the current official English Resolve manual.

    The command is explicit and has no required user input. It relies on HTTPS to
    Blackmagic's official endpoints; Blackmagic does not publish a detached manual
    signature or digest for independent publisher-content verification.
    """
    cache_dir = cache_dir or default_manual_cache_dir()
    _prepare_cache_dir(cache_dir)
    manifest_path = cache_dir / MANIFEST_NAME

    with _request(LANDING_PAGE_URL, frozenset({LANDING_PAGE_HOST})) as response:
        _validate_https_url(response.geturl(), frozenset({LANDING_PAGE_HOST}), "landing page")
        landing_page = _read_bounded(
            response, MAX_LANDING_PAGE_BYTES, "landing page", time.monotonic() + MAX_TRANSFER_SECONDS
        )
    source_url = official_manual_url(landing_page)

    with _cache_lock(cache_dir):
        metadata = _read_manifest(manifest_path)
        if metadata is not None and metadata["source_url"] == source_url:
            cached_path = cache_dir / metadata["filename"]
            digest = _valid_cached_pdf_digest(cached_path, metadata["sha256"])
            if digest:
                return ManualSyncResult(cached_path, source_url, digest, downloaded=False)

        temporary_destination = cache_dir / ".new-manual.pdf"
        digest = _download_pdf(source_url, temporary_destination)
        filename = f"DaVinciResolveReferenceManual-{digest}.pdf"
        destination = cache_dir / filename
        try:
            os.replace(temporary_destination, destination)
            _write_manifest(manifest_path, source_url, digest, filename)
        except Exception:
            temporary_destination.unlink(missing_ok=True)
            destination.unlink(missing_ok=True)
            raise
        return ManualSyncResult(destination, source_url, digest, downloaded=True)
