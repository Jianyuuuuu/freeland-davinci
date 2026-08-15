"""Download the current Resolve reference manual from Blackmagic's official site.

The manual is intentionally cached outside this repository.  It remains subject to
Blackmagic Design's terms; this module does not redistribute it.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


LANDING_PAGE_URL = "https://www.blackmagicdesign.com/uk/welcome/en/W-DRE-03"
PRODUCT_ID = "W-DRE-03"
LANDING_PAGE_HOST = "www.blackmagicdesign.com"
DOCUMENTS_HOST = "documents.blackmagicdesign.com"
USER_AGENT = "freeland-davinci/0.2 (official-manual-sync)"
MAX_MANUAL_BYTES = 500 * 1024 * 1024
MAX_REDIRECTS = 5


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
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "freeland-davinci" / "manuals"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "freeland-davinci" / "manuals"


def _validate_https_url(url: str, allowed_hosts: frozenset[str], purpose: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts:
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
        _validate_https_url(
            urljoin(req.full_url, newurl), self.allowed_hosts, "redirect"
        )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _request(url: str, allowed_hosts: frozenset[str]):
    """Open an official URL while validating its initial and redirect URLs."""
    _validate_https_url(url, allowed_hosts, "request")
    return build_opener(OfficialRedirectHandler(allowed_hosts)).open(
        Request(url, headers={"User-Agent": USER_AGENT}), timeout=60
    )


def official_manual_url(landing_page: bytes) -> str:
    """Extract Resolve's reference-manual URL from Blackmagic's product metadata."""
    page = landing_page.decode("utf-8", errors="replace")
    product_match = re.search(
        rf'"webId":"{re.escape(PRODUCT_ID)}".*?"manuals":\{{"url":"([^"]+)"',
        page,
        flags=re.DOTALL,
    )
    if not product_match:
        raise RuntimeError("Blackmagic's Resolve manual URL was not found on the official product page.")

    manual_url = product_match.group(1).replace("\\/", "/")
    _validate_official_manual_url(manual_url)
    return manual_url


def _validate_official_manual_url(manual_url: str) -> None:
    parsed = urlparse(manual_url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != DOCUMENTS_HOST
        or not parsed.path.endswith("DaVinciResolveReferenceManual.pdf")
    ):
        raise RuntimeError("Blackmagic's product page returned an unexpected manual URL.")


def _valid_cached_pdf_digest(path: Path, expected_digest: str) -> str | None:
    """Return a cache digest only when the entire local entry is trustworthy."""
    if not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        return None
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MANUAL_BYTES:
            return None
        digest = hashlib.sha256()
        total = 0
        with path.open("rb") as stream:
            first_block = stream.read(8192)
            if not first_block.startswith(b"%PDF-"):
                return None
            for block in (first_block,):
                total += len(block)
                digest.update(block)
            while block := stream.read(1024 * 1024):
                total += len(block)
                if total > MAX_MANUAL_BYTES:
                    return None
                digest.update(block)
    except OSError:
        return None
    actual_digest = digest.hexdigest()
    return actual_digest if actual_digest == expected_digest else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _download_pdf(source_url: str, destination: Path) -> str:
    """Download a bounded PDF atomically, returning its SHA-256 digest."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = 0

    with _request(source_url, frozenset({DOCUMENTS_HOST})) as response, NamedTemporaryFile(
        "wb", delete=False, dir=destination.parent, prefix=".manual-", suffix=".part"
    ) as temporary:
        temporary_path = Path(temporary.name)
        try:
            _validate_official_manual_url(response.geturl())
            first_block = response.read(8192)
            if not first_block.startswith(b"%PDF-"):
                raise RuntimeError("The official manual download did not return a PDF.")
            for block in (first_block,):
                total += len(block)
                digest.update(block)
                temporary.write(block)
            while block := response.read(1024 * 1024):
                total += len(block)
                if total > MAX_MANUAL_BYTES:
                    raise RuntimeError("The official manual exceeds the 500 MiB safety limit.")
                digest.update(block)
                temporary.write(block)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

    os.replace(temporary_path, destination)
    return digest.hexdigest()


def _write_metadata(metadata_path: Path, source_url: str, digest: str) -> None:
    """Atomically record metadata only after the PDF has been replaced."""
    with NamedTemporaryFile("w", delete=False, dir=metadata_path.parent, prefix=".manual-", suffix=".json") as temporary:
        temporary_path = Path(temporary.name)
        try:
            json.dump({"source_url": source_url, "sha256": digest}, temporary, indent=2)
            temporary.write("\n")
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
    os.replace(temporary_path, metadata_path)


def sync_official_manual(cache_dir: Path | None = None) -> ManualSyncResult:
    """Discover, download, and cache the current official English Resolve manual.

    This function has no required user input.  It always discovers the source URL
    from Blackmagic's product page, then reuses a matching local cached PDF.
    """
    cache_dir = cache_dir or default_manual_cache_dir()
    destination = cache_dir / "DaVinciResolveReferenceManual.pdf"
    metadata_path = cache_dir / "DaVinciResolveReferenceManual.json"

    with _request(LANDING_PAGE_URL, frozenset({LANDING_PAGE_HOST})) as response:
        _validate_https_url(response.geturl(), frozenset({LANDING_PAGE_HOST}), "landing page")
        source_url = official_manual_url(response.read())

    if destination.exists() and metadata_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            metadata = {}
        if isinstance(metadata, dict) and metadata.get("source_url") == source_url:
            digest = _valid_cached_pdf_digest(destination, metadata.get("sha256", ""))
            if digest:
                return ManualSyncResult(destination, source_url, digest, downloaded=False)

    digest = _download_pdf(source_url, destination)
    _write_metadata(metadata_path, source_url, digest)
    return ManualSyncResult(destination, source_url, digest, downloaded=True)
