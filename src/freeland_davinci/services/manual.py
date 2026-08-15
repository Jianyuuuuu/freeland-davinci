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
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse
from urllib.request import Request, urlopen


LANDING_PAGE_URL = "https://www.blackmagicdesign.com/uk/welcome/en/W-DRE-03"
PRODUCT_ID = "W-DRE-03"
USER_AGENT = "freeland-davinci/0.2 (+https://github.com/YOUR_ACCOUNT/freeland-davinci)"
MAX_MANUAL_BYTES = 500 * 1024 * 1024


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


def _request(url: str):
    return urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=60)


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
        or parsed.hostname != "documents.blackmagicdesign.com"
        or not parsed.path.endswith("DaVinciResolveReferenceManual.pdf")
    ):
        raise RuntimeError("Blackmagic's product page returned an unexpected manual URL.")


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

    with _request(source_url) as response, NamedTemporaryFile(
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

    shutil.move(str(temporary_path), destination)
    return digest.hexdigest()


def sync_official_manual(cache_dir: Path | None = None) -> ManualSyncResult:
    """Discover, download, and cache the current official English Resolve manual.

    This function has no required user input.  It always discovers the source URL
    from Blackmagic's product page, then reuses a matching local cached PDF.
    """
    cache_dir = cache_dir or default_manual_cache_dir()
    destination = cache_dir / "DaVinciResolveReferenceManual.pdf"
    metadata_path = cache_dir / "DaVinciResolveReferenceManual.json"

    with _request(LANDING_PAGE_URL) as response:
        source_url = official_manual_url(response.read())

    if destination.exists() and metadata_path.exists():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            metadata = {}
        if metadata.get("source_url") == source_url:
            return ManualSyncResult(destination, source_url, _sha256(destination), downloaded=False)

    digest = _download_pdf(source_url, destination)
    metadata_path.write_text(
        json.dumps({"source_url": source_url, "sha256": digest}, indent=2) + "\n",
        encoding="utf-8",
    )
    return ManualSyncResult(destination, source_url, digest, downloaded=True)
