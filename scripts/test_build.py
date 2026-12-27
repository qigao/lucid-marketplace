import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile

from build import ROOT, build, check_history


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "plugins"
        self.out = self.root.parent / "out"
        self.folder = self.root / "example.palette"
        self.theme = self.folder / "themes/demo.theme.json"
        self.scheme = self.folder / "schemes/demo.icls"
        self.manifest = self.folder / "plugin.toml"
        self.theme.parent.mkdir(parents=True)
        self.scheme.parent.mkdir()
        (self.folder / "listing.toml").write_text('author = "Demo"\nnotes = "Initial"\n', encoding="utf-8")
        self.theme.write_text(json.dumps({"name": "Demo", "dark": True, "ui": {},
                                          "editorScheme": "/schemes/demo.icls"}), encoding="utf-8")
        self.scheme.write_text('<scheme name="Demo"/>', encoding="utf-8")
        self.release("1.0.0")

    def release(self, version):
        self.manifest.write_text(f'''id = "example.palette"
name = "Demo"
description = "Demo theme"
version = "{version}"
api = "2.0.0"
capabilities = []
[[contributes.themes]]
id = "example.palette"
path = "themes/demo.theme.json"
[[contributes.color_schemes]]
id = "example.palette"
path = "schemes/demo.icls"
''', encoding="utf-8")

    def test_published_files_match_sources(self):
        records = build(ROOT / "plugins", self.out)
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
        self.release("1.1.0")
        original = self.manifest.read_text(encoding="utf-8")
        for src, dst in [('capabilities = []', 'capabilities = ["process"]'),
                         ('1.1.0', '1.1'), ('example.palette', 'lucid.blue-hour'),
                         ('themes/demo.theme.json', '../demo.theme.json'),
                         ('contributes.themes', 'contributes.commands'),
                         ('id = "example.palette"\npath = "themes', 'id = "darcula"\npath = "themes')]:
            with self.subTest(change=dst):
                self.assertIn(src, original)
                self.manifest.write_text(original.replace(src, dst), encoding="utf-8")
                with self.assertRaises(ValueError):
                    build(self.root, self.out)
                self.assertEqual(old, (self.out / "index.json").read_bytes())
                self.assertFalse((self.out / "example.palette-1.1.0.lucidplugin").exists())

    def test_invalid_theme_resources(self):
        good = json.loads(self.theme.read_bytes())
        for patch in [{"name": ""}, {"editorScheme": "schemes/unknown.icls"}, {"editorScheme": "missing.XML"},
                      {"editorScheme": False}, {"colors": {"a": "b", "b": "a"}}, {"colors": {"a": "missing"}},
                      {"ui": {"Editor": {"background": "#xx"}}}, {"islands": 1}]:
            with self.subTest(patch=patch):
                self.theme.write_text(json.dumps(good | patch), encoding="utf-8")
                with self.assertRaises(ValueError):
                    build(self.root, self.out)
        self.theme.write_text(json.dumps(good | {"editorScheme": "Darcula"}), encoding="utf-8")
        build(self.root, self.out)

    def test_invalid_scheme_resources(self):
        for xml in ['<scheme/>', '<scheme name="Demo"><colors><option name="CARET_COLOR" value="bad!"/></colors></scheme>']:
            with self.subTest(xml=xml):
                self.scheme.write_text(xml, encoding="utf-8")
                with self.assertRaises(ValueError):
                    build(self.root, self.out)
        self.manifest.write_text(self.manifest.read_text(encoding="utf-8").replace("demo.icls", "demo.scheme.json"),
                                 encoding="utf-8")
        self.theme.write_text('{"name":"Demo","dark":false,"ui":{}}', encoding="utf-8")
        target = self.scheme.with_name("demo.scheme.json")
        target.write_text('{"name":"Demo","attributes":{"TEXT":{"background":"unknown"}}}', encoding="utf-8")
        with self.assertRaises(ValueError):
            build(self.root, self.out)
        target.write_text('{"name":"Demo","attributes":{"TEXT":{"background":"FAFAFA"}}}', encoding="utf-8")
        build(self.root, self.out)

    def test_new_version_retains_archives_and_rejects_downgrades(self):
        old = build(self.root, self.out)
        archive = self.out / old[0]["package"]
        payload = archive.read_bytes()
        self.release("1.10.0")
        new = build(self.root, self.out)
        self.assertTrue((self.out / new[0]["package"]).is_file())
        self.assertEqual(payload, archive.read_bytes())
        self.release("1.9.0")
        with self.assertRaisesRegex(ValueError, "downgrade"):
            build(self.root, self.out)
        self.assertEqual(new, json.loads((self.out / "index.json").read_bytes())["plugins"])

    def test_history_protects_archives_outside_current_index(self):
        repo = self.root.parent
        catalog = repo / "catalog"
        old = build(self.root, catalog)
        archive = catalog / old[0]["package"]

        def git(*args):
            return subprocess.check_output(["git", "-c", "core.autocrlf=false", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                            "-c", "commit.gpgsign=false", *args], cwd=repo).decode().strip()

        git("init", "-q")
        git("add", "catalog")
        git("commit", "-qm", "Initial release")
        base = git("rev-parse", "HEAD")
        self.release("1.1.0")
        latest = build(self.root, catalog)
        git("add", "catalog")
        git("commit", "-qm", "New version")
        check_history(base, latest, repo)
        with self.assertRaisesRegex(ValueError, "downgrade"):
            check_history(git("rev-parse", "HEAD"), old, repo)
        archive.write_bytes(b"Different package")
        git("commit", "-qam", "Rewrite previous version")
        with self.assertRaisesRegex(ValueError, "retained unchanged"):
            check_history(base, latest, repo)
        archive.unlink()
        git("commit", "-qam", "Drop previous version")
        with self.assertRaisesRegex(ValueError, "retained unchanged"):
            check_history(base, latest, repo)

    def test_same_version_is_immutable(self):
        old = build(self.root, self.out)
        self.assertEqual(old, build(self.root, self.out))
        archive = self.out / old[0]["package"]
        payload = archive.read_bytes()
        self.scheme.write_text('<scheme name="Changed"/>', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "version"):
            build(self.root, self.out)
        self.assertEqual(old, json.loads((self.out / "index.json").read_bytes())["plugins"])
        self.assertEqual(payload, archive.read_bytes())
        (self.out / "index.json").unlink()
        with self.assertRaisesRegex(ValueError, "version"):
            build(self.root, self.out)
        self.assertEqual(payload, archive.read_bytes())


if __name__ == "__main__":
    unittest.main()
