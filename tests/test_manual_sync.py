from __future__ import annotations

import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freeland_davinci.services.manual import official_manual_url, sync_official_manual


LANDING_PAGE = b'''{"webId":"W-DRE-03","manuals":{"url":"https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"}}'''


class FakeResponse(io.BytesIO):
    def geturl(self) -> str:
        return "https://documents.blackmagicdesign.com/ca/UserManuals/DaVinciResolveReferenceManual.pdf?_v=123"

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
        responses = [FakeResponse(LANDING_PAGE), FakeResponse(b"%PDF-1.7\nmanual")]
        with TemporaryDirectory() as directory, patch(
            "freeland_davinci.services.manual._request", side_effect=responses
        ):
            result = sync_official_manual(Path(directory))

            self.assertTrue(result.downloaded)
            self.assertEqual(result.path.read_bytes(), b"%PDF-1.7\nmanual")
            metadata = json.loads((Path(directory) / "DaVinciResolveReferenceManual.json").read_text())
            self.assertEqual(metadata["source_url"], result.source_url)

        with TemporaryDirectory() as directory:
            cache = Path(directory)
            pdf = cache / "DaVinciResolveReferenceManual.pdf"
            pdf.write_bytes(b"%PDF-1.7\ncached")
            (cache / "DaVinciResolveReferenceManual.json").write_text(
                json.dumps({"source_url": official_manual_url(LANDING_PAGE)}), encoding="utf-8"
            )
            with patch(
                "freeland_davinci.services.manual._request", return_value=FakeResponse(LANDING_PAGE)
            ):
                result = sync_official_manual(cache)
            self.assertFalse(result.downloaded)
            self.assertEqual(result.path, pdf)


if __name__ == "__main__":
    unittest.main()
