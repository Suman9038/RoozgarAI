import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core import storage as storage_mod
from app.core.exceptions import StorageError


class TestDualProjectAppwriteStorage(unittest.TestCase):
    def _dual_settings(self) -> SimpleNamespace:
        return SimpleNamespace(
            APPWRITE_ENDPOINT="https://p1.example/v1/",
            APPWRITE_PROJECT_ID="proj_1",
            APPWRITE_API_KEY="key_1",
            APPWRITE_BUCKET_ID="bucket_1",
            APPWRITE_ENDPOINT_2="https://p2.example/v1/",
            APPWRITE_PROJECT_ID_2="proj_2",
            APPWRITE_API_KEY_2="key_2",
            APPWRITE_BUCKET_ID_2="bucket_2",
        )

    def test_routes_banners_social_to_primary_and_docs_logos_to_secondary(self) -> None:
        with patch.object(storage_mod, "settings", self._dual_settings()):
            svc = storage_mod.AppwriteStorageService()

        # View URL routing by file_id prefix.
        self.assertIn("p1.example/v1/storage/buckets/bucket_1/files/banners_1", svc.build_view_url("banners_1"))
        self.assertIn("project=proj_1", svc.build_view_url("social_2"))
        self.assertIn("p2.example/v1/storage/buckets/bucket_2/files/docs_3", svc.build_view_url("docs_3"))
        self.assertIn("project=proj_2", svc.build_view_url("logos_4"))

        # Upload/download/delete route to matching target.
        fake_storage = MagicMock()
        fake_storage.create_file.return_value = SimpleNamespace(id="logos_abc")
        with patch.object(svc, "_get_storage", return_value=fake_storage) as gs_mock:
            svc._upload_sync("banners_abc", "banners_abc.webp", b"x", "image/webp", "banners")
            self.assertEqual(gs_mock.call_args.args[0].bucket_id, "bucket_1")

            svc._upload_sync("logos_abc", "logos_abc.webp", b"x", "image/webp", "logos")
            self.assertEqual(gs_mock.call_args.args[0].bucket_id, "bucket_2")

            svc._download_sync("docs_xyz")
            self.assertEqual(gs_mock.call_args.args[0].project_id, "proj_2")

            svc._delete_sync("social_xyz")
            self.assertEqual(gs_mock.call_args.args[0].project_id, "proj_1")

    def test_falls_back_to_primary_when_secondary_unset(self) -> None:
        single = SimpleNamespace(
            APPWRITE_ENDPOINT="https://p1.example/v1",
            APPWRITE_PROJECT_ID="proj_1",
            APPWRITE_API_KEY="key_1",
            APPWRITE_BUCKET_ID="bucket_1",
            APPWRITE_ENDPOINT_2="",
            APPWRITE_PROJECT_ID_2="",
            APPWRITE_API_KEY_2="",
            APPWRITE_BUCKET_ID_2="",
        )
        with patch.object(storage_mod, "settings", single):
            svc = storage_mod.AppwriteStorageService()
        self.assertIn("bucket_1", svc.build_view_url("docs_1"))
        self.assertIn("bucket_1", svc.build_view_url("logos_1"))

    def test_partial_secondary_config_raises_storage_error(self) -> None:
        partial = SimpleNamespace(
            APPWRITE_ENDPOINT="https://p1.example/v1",
            APPWRITE_PROJECT_ID="proj_1",
            APPWRITE_API_KEY="key_1",
            APPWRITE_BUCKET_ID="bucket_1",
            APPWRITE_ENDPOINT_2="https://p2.example/v1",
            APPWRITE_PROJECT_ID_2="proj_2",
            APPWRITE_API_KEY_2="",
            APPWRITE_BUCKET_ID_2="bucket_2",
        )
        with patch.object(storage_mod, "settings", partial):
            with self.assertRaises(StorageError):
                storage_mod.AppwriteStorageService()


if __name__ == "__main__":
    unittest.main()
