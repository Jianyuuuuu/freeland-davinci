from __future__ import annotations

import io
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.request import Request

from freeland_davinci.services.manual import (
    DOCUMENTS_HOST,
    LANDING_PAGE_HOST,
    OfficialRedirectHandler,
    _download_pdf,
    _read_manifest,
    official_manual_url,
    sync_official_manual,
)


LANDING_PAGE = b'''{"webId":"W-DRE-03","manuals":{"url":"https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"}}'''
LANDING_PAGE_URL = "https://www.blackmagicdesign.com/uk/welcome/en/W-DRE-03"
PDF = b"%PDF-1.7\nmanual\n%%EOF\n"


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str | None = None, content_length: str | None = None) -> None:
        super().__init__(data)
        self.url = url or "https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"
        self.headers = {} if content_length is None else {"Content-Length": content_length}

    def geturl(self) -> str:
        return self.url

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class ManualSyncTests(unittest.TestCase):
    @staticmethod
    def _write_manifest(cache: Path, source_url: str, digest: str, filename: str) -> None:
        (cache / "current.json").write_text(
            json.dumps({"source_url": source_url, "sha256": digest, "filename": filename}),
            encoding="utf-8",
        )

    def test_official_url_is_extracted_and_validated(self) -> None:
        self.assertEqual(
            official_manual_url(LANDING_PAGE),
            "https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123",
        )

    def test_repeated_product_markers_do_not_trigger_global_regex_scanning(self) -> None:
        hostile_landing_page = b'{"webId":"W-DRE-03","x":0}' * 10_000
        with self.assertRaises(RuntimeError):
            official_manual_url(hostile_landing_page)

    def test_sync_downloads_once_then_reuses_matching_cache(self) -> None:
        responses = [FakeResponse(LANDING_PAGE, LANDING_PAGE_URL), FakeResponse(PDF)]
        with TemporaryDirectory() as directory, patch(
            "freeland_davinci.services.manual._request", side_effect=responses
        ):
            result = sync_official_manual(Path(directory))

            self.assertTrue(result.downloaded)
            self.assertEqual(result.path.read_bytes(), PDF)
            metadata = json.loads((Path(directory) / "current.json").read_text())
            self.assertEqual(metadata["source_url"], result.source_url)
            self.assertEqual(metadata["sha256"], result.sha256)
            self.assertEqual(metadata["filename"], result.path.name)

        with TemporaryDirectory() as directory:
            cache = Path(directory)
            contents = b"%PDF-1.7\ncached\n%%EOF\n"
            digest = hashlib.sha256(contents).hexdigest()
            pdf = cache / f"DaVinciResolveReferenceManual-{digest}.pdf"
            pdf.write_bytes(contents)
            digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
            self._write_manifest(cache, official_manual_url(LANDING_PAGE), digest, pdf.name)
            with patch(
                "freeland_davinci.services.manual._request", return_value=FakeResponse(LANDING_PAGE, LANDING_PAGE_URL)
            ):
                result = sync_official_manual(cache)
            self.assertFalse(result.downloaded)
            self.assertEqual(result.path, pdf)

    def test_corrupt_cache_is_replaced(self) -> None:
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            digest = "0" * 64
            pdf = cache / f"DaVinciResolveReferenceManual-{digest}.pdf"
            pdf.write_bytes(b"not a PDF")
            self._write_manifest(cache, official_manual_url(LANDING_PAGE), digest, pdf.name)
            replacement = b"%PDF-1.7\nreplacement\n%%EOF\n"
            responses = [FakeResponse(LANDING_PAGE, LANDING_PAGE_URL), FakeResponse(replacement)]
            with patch("freeland_davinci.services.manual._request", side_effect=responses):
                result = sync_official_manual(cache)
            self.assertTrue(result.downloaded)
            self.assertEqual(result.path.read_bytes(), replacement)

    def test_redirect_handler_rejects_official_domain_escape_and_downgrade(self) -> None:
        request = Request("https://documents.blackmagicdesign.com/manual.pdf")
        for target in (
            "https://example.com/manual.pdf",
            "http://documents.blackmagicdesign.com/manual.pdf",
            "https://documents.blackmagicdesign.com:8443/manual.pdf",
        ):
            with self.subTest(target=target):
                with self.assertRaises(RuntimeError):
                    OfficialRedirectHandler(frozenset({DOCUMENTS_HOST})).redirect_request(
                        request, None, 302, "Found", {}, target
                    )

    def test_redirect_handler_enforces_five_hop_limit(self) -> None:
        handler = OfficialRedirectHandler(frozenset({DOCUMENTS_HOST}))
        request = Request("https://documents.blackmagicdesign.com/manual.pdf")
        with patch.object(OfficialRedirectHandler.__mro__[1], "redirect_request", return_value=request):
            for _ in range(5):
                handler.redirect_request(request, None, 302, "Found", {}, "/manual.pdf")
            with self.assertRaises(RuntimeError):
                handler.redirect_request(request, None, 302, "Found", {}, "/manual.pdf")

    def test_download_rejects_unexpected_final_url_and_cleans_partial_file(self) -> None:
        with TemporaryDirectory() as directory, patch(
            "freeland_davinci.services.manual._request",
            return_value=FakeResponse(b"%PDF-1.7\nmanual", "https://example.com/manual.pdf"),
        ):
            destination = Path(directory) / "manual.pdf"
            with self.assertRaises(RuntimeError):
                _download_pdf(official_manual_url(LANDING_PAGE), destination)
            self.assertFalse(destination.exists())
            self.assertFalse(list(Path(directory).glob(".manual-*.part")))

    def test_oversized_landing_page_is_rejected_before_parsing(self) -> None:
        with TemporaryDirectory() as directory, patch(
            "freeland_davinci.services.manual.MAX_LANDING_PAGE_BYTES", 16
        ), patch(
            "freeland_davinci.services.manual._request",
            return_value=FakeResponse(b"x" * 17, LANDING_PAGE_URL),
        ):
            with self.assertRaises(RuntimeError):
                sync_official_manual(Path(directory))

    def test_unsafe_manifest_is_not_followed(self) -> None:
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            target = cache / "outside.json"
            target.write_text("{}", encoding="utf-8")
            manifest = cache / "current.json"
            try:
                manifest.symlink_to(target)
            except OSError:
                self.skipTest("Symbolic links are unavailable on this platform")
            self.assertIsNone(_read_manifest(manifest))


if __name__ == "__main__":
    unittest.main()
