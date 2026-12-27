import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from zipfile import ZipFile

from build import ROOT, build


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "plugins"
        self.out = self.root.parent / "out"
        shutil.copytree(ROOT / "plugins", self.root)
        self.manifest = self.root / "palette.lagoon" / "plugin.toml"

    def test_published_files_match_sources(self):
        records = build(self.root, self.out)
        index = (self.out / "index.json").read_bytes()
        self.assertEqual(records, json.loads(index)["plugins"])
        for row in records:
            path = self.out / row["package"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), row["sha256"])
            with ZipFile(path) as archive:
                self.assertIn("plugin.toml", archive.namelist())
                self.assertNotIn("listing.toml", archive.namelist())
        for path in self.out.iterdir():
            self.assertEqual(path.read_bytes(), (ROOT / "catalog" / path.name).read_bytes(), path.name)

    def test_invalid_submissions_do_not_replace_the_index(self):
        build(self.root, self.out)
        old = (self.out / "index.json").read_bytes()
        original = self.manifest.read_text(encoding="utf-8")
        for src, dst in [('capabilities = []', 'capabilities = ["process"]'),
                         ('1.0.0', '1.0'), ('palette.lagoon', 'lucid.blue-hour'),
                         ('themes/lagoon.theme.json', '../lagoon.theme.json'),
                         ('contributes.themes', 'contributes.commands')]:
            with self.subTest(change=dst):
                self.manifest.write_text(original.replace(src, dst), encoding="utf-8")
                with self.assertRaises(ValueError):
                    build(self.root, self.out)
                self.assertEqual(old, (self.out / "index.json").read_bytes())

    def test_new_version_has_new_archive(self):
        build(self.root, self.out)
        self.manifest.write_text(self.manifest.read_text(encoding="utf-8").replace("1.0.0", "1.1.0"), encoding="utf-8")
        build(self.root, self.out)
        for version in ["1.0.0", "1.1.0"]:
            self.assertTrue((self.out / f"palette.lagoon-{version}.lucidplugin").is_file())


if __name__ == "__main__":
    unittest.main()
