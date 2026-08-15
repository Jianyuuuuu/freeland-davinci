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
    official_manual_url,
    sync_official_manual,
)


LANDING_PAGE = b'''{"webId":"W-DRE-03","manuals":{"url":"https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"}}'''
LANDING_PAGE_URL = "https://www.blackmagicdesign.com/uk/welcome/en/W-DRE-03"


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, url: str | None = None) -> None:
        super().__init__(data)
        self.url = url or "https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"

    def geturl(self) -> str:
        return self.url

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class ManualSyncTests(unittest.TestCase):
    def test_official_url_is_extracted_and_validated(self) -> None:
        self.assertEqual(
            official_manual_url(LANDING_PAGE),
            "https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123",
        )

    def test_sync_downloads_once_then_reuses_matching_cache(self) -> None:
        responses = [FakeResponse(LANDING_PAGE, LANDING_PAGE_URL), FakeResponse(b"%PDF-1.7\nmanual")]
        with TemporaryDirectory() as directory, patch(
            "freeland_davinci.services.manual._request", side_effect=responses
        ):
            result = sync_official_manual(Path(directory))

            self.assertTrue(result.downloaded)
            self.assertEqual(result.path.read_bytes(), b"%PDF-1.7\nmanual")
            metadata = json.loads((Path(directory) / "DaVinciResolveReferenceManual.json").read_text())
            self.assertEqual(metadata["source_url"], result.source_url)
            self.assertEqual(metadata["sha256"], result.sha256)

        with TemporaryDirectory() as directory:
            cache = Path(directory)
            pdf = cache / "DaVinciResolveReferenceManual.pdf"
            pdf.write_bytes(b"%PDF-1.7\ncached")
            digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
            (cache / "DaVinciResolveReferenceManual.json").write_text(
                json.dumps({"source_url": official_manual_url(LANDING_PAGE), "sha256": digest}), encoding="utf-8"
            )
            with patch(
                "freeland_davinci.services.manual._request", return_value=FakeResponse(LANDING_PAGE, LANDING_PAGE_URL)
            ):
                result = sync_official_manual(cache)
            self.assertFalse(result.downloaded)
            self.assertEqual(result.path, pdf)

    def test_corrupt_cache_is_replaced(self) -> None:
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            pdf = cache / "DaVinciResolveReferenceManual.pdf"
            pdf.write_bytes(b"not a PDF")
            (cache / "DaVinciResolveReferenceManual.json").write_text(
                json.dumps({"source_url": official_manual_url(LANDING_PAGE), "sha256": "0" * 64}),
                encoding="utf-8",
            )
            responses = [FakeResponse(LANDING_PAGE, LANDING_PAGE_URL), FakeResponse(b"%PDF-1.7\nreplacement")]
            with patch("freeland_davinci.services.manual._request", side_effect=responses):
                result = sync_official_manual(cache)
            self.assertTrue(result.downloaded)
            self.assertEqual(pdf.read_bytes(), b"%PDF-1.7\nreplacement")

    def test_redirect_handler_rejects_official_domain_escape_and_downgrade(self) -> None:
        handler = OfficialRedirectHandler(frozenset({DOCUMENTS_HOST}))
        request = Request("https://documents.blackmagicdesign.com/manual.pdf")
        for target in ("https://example.com/manual.pdf", "http://documents.blackmagicdesign.com/manual.pdf"):
            with self.subTest(target=target):
                with self.assertRaises(RuntimeError):
                    handler.redirect_request(request, None, 302, "Found", {}, target)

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


if __name__ == "__main__":
    unittest.main()
