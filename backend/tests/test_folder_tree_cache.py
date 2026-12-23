import unittest
from unittest.mock import patch

from backend.services import storage
from backend.services.cache import app_cache


class FolderTreeCacheTest(unittest.TestCase):
    def setUp(self):
        app_cache.clear()
        self.addCleanup(app_cache.clear)

    def _cached_tree(self):
        calls = []

        def load():
            calls.append(1)
            return {"roots": [], "image_count": len(calls), "folder_count": 0}

        with patch.object(storage.app_cache, "get_or_set", return_value={}) as get_or_set:
            storage.build_folder_tree()
        key = get_or_set.call_args.args[0]
        tags = get_or_set.call_args.kwargs["tags"]
        app_cache.get_or_set(key, load, tags=tags)
        return key, load, tags, calls

    def test_regrouping_progress_keeps_the_folder_tree(self):
        key, load, tags, calls = self._cached_tree()

        storage.invalidate_image_query_cache(folders=False)
        storage.invalidate_query_cache_tags(storage.QUERY_CACHE_TAG_IMAGES)
        app_cache.get_or_set(key, load, tags=tags)

        self.assertEqual(len(calls), 1)

    def test_image_writes_rebuild_the_folder_tree(self):
        key, load, tags, calls = self._cached_tree()

        storage.invalidate_image_query_cache()
        app_cache.get_or_set(key, load, tags=tags)

        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
