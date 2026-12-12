import unittest
from contextlib import closing

from backend.db import schema
from backend.services import storage
from backend.tests.test_location_aliases import AliasLibraryCase


class FolderTreeAliasTest(AliasLibraryCase):
    def test_folder_tree_lists_a_symlinked_photo_only_below_its_real_folder(self):
        with closing(schema.get_conn()) as conn:
            path = self.real / "both.jpg"
            path.touch()
            image_id = conn.execute(
                "INSERT INTO image(path,directory,filename,processed_at) VALUES (?,?,?,CURRENT_TIMESTAMP)",
                (str(path), str(path.parent), path.name),
            ).lastrowid
            for location in (self.alias_of(path), path):
                conn.execute(
                    "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                    (image_id, str(location), str(location.parent), location.name),
                )
            conn.commit()

        tree = storage.build_folder_tree()

        folders = []
        pending = list(tree["roots"])
        while pending:
            node = pending.pop()
            folders.append(node["path"])
            pending.extend(node["children"])
        self.assertIn(str(self.real), folders)
        self.assertNotIn(str(self.alias_of(self.real)), folders)
        self.assertEqual(tree["image_count"], 1)


if __name__ == "__main__":
    unittest.main()
