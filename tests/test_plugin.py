"""Check Git marketplace paths and the upload independently of installed plugins."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
module = importlib.util.spec_from_file_location("pack_plugin", ROOT / "scripts/pack_plugin.py")
plugin = importlib.util.module_from_spec(module)
module.loader.exec_module(plugin)


class Plugin(unittest.TestCase):
    def test_lockfile_and_manifests_carry_the_package_version(self):
        version = json.loads((ROOT / "package.json").read_text())["version"]
        lock = json.loads((ROOT / "package-lock.json").read_text())
        self.assertEqual((lock["version"], lock["packages"][""]["version"]), (version, version))
        for platform in ("claude", "codex"):
            with self.subTest(platform=platform):
                manifest = json.loads((ROOT / f"skills/.{platform}-plugin/plugin.json").read_text())
                self.assertEqual(manifest["version"], version)

    def test_a_version_mismatch_keeps_the_archive_built_before(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = plugin.pack(folder)
        valid = archive.read_bytes()
        for platform in ("claude", "codex"):
            manifest = folder / f".{platform}-plugin/plugin.json"
            manifest.parent.mkdir()
            manifest.write_text(json.dumps({"version": "0.0.0"}))
        with (
            mock.patch.object(plugin, "PLUGIN", folder),
            self.assertRaisesRegex(ValueError, "must match package version"),
        ):
            plugin.pack(folder)
        self.assertEqual(archive.read_bytes(), valid)

    def test_marketplaces_and_upload_share_the_same_skill(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bundle = self.enterContext(ZipFile(plugin.pack(folder)))
        self.assertIsNone(bundle.testzip())
        files = {"README.md", "LICENSE", "assets/icon.png"}
        for platform, catalog in (("claude", ".claude-plugin"), ("codex", ".agents/plugins")):
            marketplace = json.loads((ROOT / catalog / "marketplace.json").read_text())
            self.assertEqual(marketplace["name"], "inode64")
            (entry,) = marketplace["plugins"]
            source = entry["source"]
            base = ROOT / (source if platform == "claude" else source["path"])
            manifest = f".{platform}-plugin/plugin.json"
            files.add(manifest)
            local = json.loads((base / manifest).read_text())
            self.assertEqual(entry["name"], local["name"])
            path = local["skills"][0] if platform == "claude" else local["skills"]
            self.assertEqual(base / path, ROOT / "skills/ui-spec")
            uploaded = json.loads(bundle.read(manifest))
            self.assertEqual(uploaded, {**local, "skills": "./skills/"})
            if platform == "codex":
                for key in ("composerIcon", "logo"):
                    icon = Path(uploaded["interface"][key])
                    self.assertEqual(bundle.read(icon.as_posix()), (base / icon).read_bytes())
        for name in (
            "SKILL.md",
            "agents/openai.yaml",
            "references/format.md",
            "references/schema.json",
            "references/verification.md",
            "scripts/ui-spec.py",
            "scripts/ui-spec-browser.js",
            "scripts/ui-spec-overlay.js",
        ):
            path = f"skills/ui-spec/{name}"
            files.add(path)
            self.assertEqual(bundle.read(path), (ROOT / path).read_bytes())
        self.assertCountEqual(bundle.namelist(), files)
