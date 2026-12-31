"""Check the schema against the documents written by the editor."""

import argparse
import contextlib
import json
import re
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from jsonschema import Draft202012Validator
from test_ui_spec import parity_documents, sample, uispec

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "skills/ui-spec/references/schema.json"


class Schema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        cls.validator = Draft202012Validator(schema)

    def test_fields_and_limits_match_the_helper(self):
        schema = self.validator.schema
        widths = schema["$defs"]["breakpoints"]["properties"]
        element = schema["$defs"]["element"]["properties"]
        before = element["before"]["properties"]
        for name, fields, keys in (
            ("document", schema["properties"], uispec.TOP_KEYS),
            ("breakpoints", widths, uispec.BREAKPOINT_KEYS),
            ("element", element, uispec.ELEMENT_KEYS),
            ("devices", element["devices"]["properties"], uispec.DEVICE_KEYS),
            ("before", before, uispec.BEFORE_KEYS),
            ("before.devices", before["devices"]["properties"], uispec.DEVICE_KEYS),
        ):
            with self.subTest(name):
                self.assertCountEqual(fields, keys)
        self.assertEqual(schema["properties"]["version"]["const"], uispec.VERSION)
        self.assertEqual(schema["properties"]["page"]["maxLength"], uispec.PAGE_LIMIT)
        self.assertEqual(widths["desktop"]["maximum"], uispec.MAX_WIDTH)

    def test_canonical_documents_from_the_helper_and_inspector_match_the_schema(self):
        normalized, _ = parity_documents()
        for _, document in normalized:
            with self.subTest(document=document):
                self.validator.validate(document)

    def test_examples_and_pending_fields(self):
        for path in (ROOT / "ui-spec").glob("*.yaml"):
            with self.subTest(path=path):
                spec = uispec.parse_yaml(path.read_text(encoding="utf-8"))
                self.validator.validate(spec)
                for item in spec["elements"].values():
                    self.assertEqual(list(uispec.pending_tasks(item)), [])
        before = {
            "description": None,
            "breakpoints": {"tablet": 600, "desktop": 900},
            "devices": dict.fromkeys(uispec.DEVICE_KEYS, "Old"),
        }
        self.validator.validate(sample(before=before, devices=dict.fromkeys(uispec.DEVICE_KEYS, "Updated")))
        self.validator.validate(sample(before={"devices": {"mobile": None}, "breakpoints": None}))
        self.validator.validate({"version": 1, "page": "/", "elements": {"x": {"selector": "#x"}}})

    def test_documents_in_the_documentation_follow_the_format(self):
        block = re.compile(r"^```(yaml|json)\n(.+?)^```", re.MULTILINE | re.DOTALL)
        paths = [ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *(ROOT / "skills").rglob("*.md")]
        examples = [
            (path.relative_to(ROOT).as_posix(), kind, text)
            for path in paths
            for kind, text in block.findall(path.read_text(encoding="utf-8"))
        ]
        self.assertTrue(examples)
        configs = 0
        for name, kind, text in examples:
            with self.subTest(name=name, kind=kind):
                if kind == "json":
                    self.assertIsInstance(json.loads(text), (dict, list))
                elif text.startswith("version: 1\npage:"):
                    self.validator.validate(uispec.parse_yaml(text))
                elif text.startswith("version: 1\nbrowser:"):
                    configs += 1
                    with (
                        tempfile.TemporaryDirectory() as tmp,
                        contextlib.chdir(tmp),
                        mock.patch.object(uispec, "connection_error", return_value=None),
                    ):
                        Path(uispec.CONFIG_FILE).write_text(text, encoding="utf-8")
                        for dev in (False, True):
                            args = argparse.Namespace(url=None, dev=dev, panel=None, exclude=[])
                            uispec.browser_settings(args)
                else:
                    wrapped = "version: 1\npage: /\nelements:\n" + textwrap.indent(text, "  ")
                    self.validator.validate(uispec.parse_yaml(wrapped))
        self.assertGreater(configs, 0)

    def test_isolated_checkout_example_lists_only_the_two_sample_tasks(self):
        path = ROOT / "examples/pending/checkout.yaml"
        spec = uispec.parse_yaml(path.read_text(encoding="utf-8"))
        self.validator.validate(spec)
        self.assertEqual(uispec.file_name(spec["page"]), path.name)
        item = spec["elements"]["amount"]
        tasks = list(uispec.pending_tasks(item))
        self.assertEqual(
            [(task["type"], uispec.task_text(task, numbered=False)) for task in tasks],
            [("chat", item["chat"][0]), ("change", 'devices.mobile "Align right" → "Full width"')],
        )

    def test_invalid_shapes(self):
        for data in (
            {**sample(), "version": uispec.VERSION + 1},
            {**sample(), "version": "1"},
            {k: v for k, v in sample().items() if k != "version"},
            sample("relative"),
            sample("/bad\x01page"),
            sample(selector=" "),
            sample(selector="\ufeff"),
            {**sample(), "elements": {" \ufeff\u2028": {"selector": "#pay"}}},
            sample(general="Unknown"),
            sample(devices={"watch": "Hidden"}),
            sample(breakpoints={"mobile": 0, "tablet": 700, "desktop": 960}),
            sample(breakpoints={"tablet": 768, "desktop": 2**53}),
            sample(changes={"description": {"after": "New"}}),
            sample(before={}),
            sample(before={"devices": {}}),
            sample(before={"devices.mobile": "Hidden"}),
            sample(before={"devices": {"mobile": 0}}),
            sample(before={"devices": {"watch": "Hidden"}}),
            sample(before={"rules": ["Keep"]}),
            sample(before={"description": {"before": "Old"}}),
            sample(before={"breakpoints": {"tablet": 600}}),
        ):
            with self.subTest(data=data):
                self.assertFalse(self.validator.is_valid(data))
