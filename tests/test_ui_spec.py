"""Tests for the UI Spec format, server and validator."""

import argparse
import contextlib
import hashlib
import html
import http.client
import http.server
import importlib.util
import io
import json
import os
import runpy
import shutil
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "skills/ui-spec/scripts/ui-spec.py"
_spec = importlib.util.spec_from_file_location("ui_spec", SCRIPT)
uispec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uispec)

LOCAL = "http://localhost:8000"
ALLOWED = "https://shop.wip.example"
CART = "/ui-spec?page=/cart"
JSON_TYPE = "application/json"
# Only a request that hangs gets here. A busy machine can need more than 5 seconds for one of 1 MiB.
HANG_SECONDS = 60


# Cases that the helper and the inspector must decide alike. browser.py reads them too.
PARITY = json.loads(Path(__file__).with_name("parity.json").read_text(encoding="utf-8"))


def parity_documents():
    """Return the shared documents, each with its normalized form, and those that both sides reject."""

    def around(element):
        return {"version": 1, "page": "/cart", "elements": {"pay": element}}

    documents, elements = PARITY["documents"], PARITY["elements"]
    return (
        [*documents["normalized"], *([around(old), around(new)] for old, new in elements["normalized"])],
        [*documents["rejected"], *map(around, elements["rejected"])],
    )


def encode(spec):
    """Lay out a document as the server saves it."""
    return uispec.to_yaml(uispec.normalize(spec))


def revised(url, saved):
    """Address the revision that an earlier read or save returned."""
    return f"{url}&revision={saved['revision']}"


def sample(page="/cart", **element):
    item = {"selector": "#cart-title", "label": "Cart title", "chat": ["Show the count"]}
    item.update(element)
    return {
        "version": 1,
        "page": page,
        "breakpoints": {"tablet": 768, "desktop": 1024},
        "elements": {"cart-title": item},
    }


def usage_error(case, *arguments):
    """Return what the command writes when it rejects its arguments before starting."""
    with contextlib.redirect_stderr(io.StringIO()) as errors, case.assertRaises(SystemExit) as result:
        uispec.main(arguments)
    case.assertEqual(result.exception.code, 2)
    return errors.getvalue()


def restore_signals(case):
    for stop in uispec.STOP_SIGNALS:
        case.addCleanup(signal.signal, stop, signal.getsignal(stop))


class Format(unittest.TestCase):
    def test_types_name_the_fields_of_the_format(self):
        for fields, keys in (
            (uispec.Spec, uispec.TOP_KEYS),
            (uispec.Breakpoints, uispec.BREAKPOINT_KEYS),
            (uispec.Element, uispec.ELEMENT_KEYS),
            (uispec.Before, uispec.BEFORE_KEYS),
        ):
            with self.subTest(fields.__name__):
                self.assertCountEqual(fields.__required_keys__ | fields.__optional_keys__, keys)

    def test_file_names(self):
        for page, name in PARITY["file_names"].items():
            with self.subTest(page=page):
                self.assertEqual(uispec.file_name(page), name)

    def test_only_a_direct_id_is_stable(self):
        for kind, selectors in PARITY["selectors"].items():
            for selector in selectors:
                with self.subTest(selector=selector):
                    self.assertEqual(uispec.positional(selector), kind == "unstable")

    def test_normalized_documents(self):
        normalized, rejected = parity_documents()
        for document, expected in normalized:
            with self.subTest(document=document):
                self.assertEqual(uispec.normalize(document), expected)
                self.assertEqual(uispec.parse_yaml(uispec.to_yaml(expected)), expected)
        for document in rejected:
            with self.subTest(document=document), self.assertRaises(uispec.SpecError):
                uispec.normalize(document)

    def test_round_trip_keeps_the_file_order(self):
        devices = {"mobile": "Stacked", "touch": "Opens on tap", "print": "Hidden"}
        data = sample(rules=["hide if value(count) is 0"], devices=devices, description="Title", view="#tab-a")
        text = encode(data)
        self.assertTrue(text.startswith(uispec.HEADER))
        self.assertEqual(uispec.parse_yaml(text), uispec.normalize(data))
        keys = ["selector:", "view:", "label:", "description:", "devices:", "rules:", "chat:"]
        positions = [text.index(key) for key in keys]
        self.assertEqual(positions, sorted(positions))

    def test_round_trip_keeps_line_breaks_and_control_characters(self):
        texts = ["tab\tinside", "next\x85line", "separator\u2028line", "two\n\u2029lines", "delete\x7f", "\ufeffmark"]
        texts.append("two\nlines\n")
        data = sample(chat=texts)
        data["elements"]["next\x85key"] = {"selector": "#a"}
        text = encode(data)
        self.assertEqual(uispec.parse_yaml(text), uispec.normalize(data))
        # Only YAML 1.1 readers such as PyYAML take these for line breaks.
        self.assertNotRegex(text, "[\x85\u2028\u2029]")

    def test_keys_sort_naturally_even_when_a_digit_is_not_a_number(self):
        data = sample()
        data["elements"] = {key: {"selector": "#a"} for key in ("x1²", "item10", "①", "item2", "²")}
        self.assertEqual(list(uispec.normalize(data)["elements"]), ["item2", "item10", "x1²", "²", "①"])

    def test_pending_field_changes_round_trip_and_reject_invalid_shapes(self):
        before = {
            "devices": {"mobile": "Aligned left", "tablet": None, "print": "Visible"},
            "description": None,
            "breakpoints": {"tablet": 620, "desktop": 960},
        }
        data = sample(before=before, description="New", devices={"mobile": "Centered", "tablet": "Full width"})
        self.assertEqual(uispec.parse_yaml(encode(data)), data)
        for invalid in (
            {},
            None,
            {"devices.watch": "text"},
            {"devices": {}},
            {"devices": {"watch": "old"}},
            {"label": "text"},
            {"description": {"before": "same", "after": "same"}},
            {"description": ""},
            {"devices": {"print": 42}},
            {"breakpoints": "text"},
            {"breakpoints": {"tablet": 960, "desktop": 600}},
            {"rules": ["Old"]},
            {"chat": ["Message"]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(uispec.SpecError):
                uispec.normalize(sample(before=invalid))

    def test_text_stays_text_as_in_yaml_1_2(self):
        text = encode(sample())
        text = text.replace("label: Cart title", "label: no").replace("- Show the count", "- 10:30")
        element = uispec.parse_yaml(text)["elements"]["cart-title"]
        self.assertEqual(element["label"], "no")
        self.assertEqual(element["chat"], ["10:30"])

    def test_optional_document_and_element_breakpoints(self):
        limits = {"tablet": 600, "desktop": 960}
        elements = {"title": {"selector": "#title"}, "menu": {"selector": "#menu", "breakpoints": limits}}
        for page in ("/cart", "@global"):
            for widths in ({}, {"breakpoints": limits}):
                with self.subTest(page=page, widths=widths):
                    doc = {"version": 1, "page": page, **widths, "elements": elements}
                    self.assertEqual(uispec.parse_yaml(encode(doc)), doc)

    def test_same_breakpoint_validation_on_document_and_element(self):
        for invalid in (
            {},
            {"tablet": 600, "desktop": 600},
            {"tablet": 0, "desktop": 2},
            {"tablet": -1, "desktop": 2},
            {"tablet": 768, "desktop": 2**53},
            {"mobile": 0, "tablet": 1, "desktop": 2},
            {"mobile": -1, "tablet": 1, "desktop": 2},
            {"tablet": 500.5, "desktop": 900},
            {"tablet": 1, "desktop": 2, "touch": 3},
        ):
            for data in ({**sample(), "breakpoints": invalid}, sample(breakpoints=invalid)):
                with self.subTest(data=data), self.assertRaisesRegex(uispec.SpecError, "breakpoints"):
                    encode(data)

    def test_optional_fields_keep_order_omit_empty_values_and_reject_wrong_types(self):
        data = sample(view=None, description="", devices={"tablet": "", "print": "Hide"}, rules=[], chat=None)
        item = uispec.normalize(data)["elements"]["cart-title"]
        self.assertEqual(item, {"selector": "#cart-title", "label": "Cart title", "devices": {"print": "Hide"}})
        for field in ("view", "description", "label", "rules", "chat"):
            with self.subTest(field), self.assertRaisesRegex(uispec.SpecError, f"cart-title[.]{field}"):
                encode(sample(**{field: 0}))
        with self.assertRaisesRegex(uispec.SpecError, "cart-title[.]devices[.]touch"):
            encode(sample(devices={"touch": False}))

    def test_messages_keep_their_field_and_wording(self):
        messages = ["hide if bad", "Mostrar `#Importe` en euros", "show if value(x) is greater than ???"]
        for field in ("rules", "chat"):
            with self.subTest(field=field):
                data = sample(**{field: messages})
                self.assertEqual(uispec.parse_yaml(encode(data)), data)

    def test_invalid_specs(self):
        valid = encode(sample())
        cases = {
            "unknown field": valid.replace("label:", "lable:"),
            "version must be 1": valid.replace("version: 1", f"version: {uispec.VERSION + 1}"),
            "unknown field 'general'": valid.replace("label:", "general:"),
            "unknown field 'spec'": valid.replace("label: Cart title", "spec: [Example]"),
            "whole number": valid.replace("version: 1", "version: '1'"),
            "page must be": valid.replace("page: /cart", "page: cart"),
            "breakpoints": valid.replace("tablet: 768", "tablet: 2000"),
            "unknown field 'print' in breakpoints": valid.replace("desktop: 1024", "desktop: 1024\n  print: 0"),
            "selector": valid.replace("selector: '#cart-title'", "selector: ''"),
            "needs a key and a selector": valid.replace("selector: '#cart-title'", 'selector: "\\uFEFF"'),
            "every element needs a key": valid.replace("cart-title:", '"\\uFEFF ":'),
            "repeated": valid.replace("version: 1", "version: 1\nversion: 1"),
            "label must be valid Unicode": valid.replace("label: Cart title", 'label: "\\uD83D"'),
            "key that is not valid text": valid.replace("cart-title:", '"\\uD83D":'),
            "empty": "# nothing\n",
            "invalid YAML": "version: [1\n",
            # Python 3.10 to 3.12 report this escape as an overflow and later versions as a wrong value.
            "invalid YAML: (Python int|chr)": valid.replace("label: Cart title", 'label: "\\UFFFFFFFF"'),
        }
        for message, text in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(uispec.SpecError, message):
                uispec.parse_yaml(text)


class Server(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ui-spec"
        self.enterContext(mock.patch.object(uispec.Handler, "log_message", lambda *_: None))
        self.server = self.enterContext(uispec.make_server(self.dir, port=0, origins={ALLOWED}))
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def test_start_does_not_wait_for_a_name_lookup(self):
        slow = mock.patch.object(uispec.socket, "getfqdn", side_effect=AssertionError("looked up a name"))
        with slow, uispec.make_server(self.dir, port=0) as server:
            self.assertEqual(server.server_port, server.server_address[1])

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=HANG_SECONDS)
        self.addCleanup(connection.close)
        sent = {"Origin": LOCAL}
        if body is not None:
            sent["Content-Type"] = JSON_TYPE
            body = json.dumps(body) if not isinstance(body, (str, bytes)) else body
        sent.update(headers or {})
        connection.request(method, path, body=body, headers={k: v for k, v in sent.items() if v is not None})
        response = connection.getresponse()
        data = response.read()
        payload = json.loads(data) if data and response.getheader("Content-Type", "").startswith(JSON_TYPE) else data
        return response, payload

    def test_closing_waits_for_the_save_in_progress(self):
        write, writing = uispec.write_atomic, threading.Event()

        def slow_write(*args):
            writing.set()
            # Enough for a server that does not wait to be closed by then.
            time.sleep(0.2)
            write(*args)

        replies = []
        client = threading.Thread(target=lambda: replies.append(self.request("POST", CART, sample())[0].status))
        with mock.patch.object(uispec, "write_atomic", side_effect=slow_write):
            with uispec.make_server(self.dir, port=0) as server:
                self.port = server.server_address[1]
                threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
                client.start()
                self.assertTrue(writing.wait(timeout=HANG_SECONDS))
                server.shutdown()
            # The process ends here, and a lock left behind would refuse every later save.
            self.assertEqual([path.name for path in self.dir.iterdir()], ["cart.yaml"])
        client.join(timeout=HANG_SECONDS)
        self.assertEqual(replies, [200])

    def raw_request(self, line):
        with (
            socket.create_connection(("127.0.0.1", self.port), timeout=HANG_SECONDS) as client,
            client.makefile("rb") as reply,
        ):
            client.sendall(f"{line} HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
            return reply.read()

    def test_saves_and_reads_the_page_file(self):
        response, payload = self.request("GET", CART)
        self.assertEqual(response.status, 200)
        self.assertEqual(payload, {"spec": None, "file": "ui-spec/cart.yaml", "revision": "missing"})
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), LOCAL)

        response, payload = self.request("POST", CART, sample())
        self.assertEqual(response.status, 200, payload)
        path = self.dir / "cart.yaml"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertTrue(path.read_text().startswith(uispec.HEADER))
        self.assertEqual([p.name for p in self.dir.iterdir()], ["cart.yaml"])

        response, payload = self.request("GET", CART)
        self.assertEqual(payload["spec"], uispec.normalize(sample()))
        self.assertEqual(payload["revision"], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_invalid_documents_cannot_replace_a_saved_document(self):
        response, saved = self.request("POST", CART, sample())
        self.assertEqual(response.status, 200, saved)
        target = revised(CART, saved)
        for invalid in (
            {**sample(), "version": uispec.VERSION + 1},
            sample(general="Example"),
            sample(spec=["Example"]),
            sample(changes={"rules": {"added": ["New"]}}),
            sample(chat=["First", None]),
            sample(rules=[None]),
            sample(breakpoints={"mobile": 0, "tablet": 600, "desktop": 960}),
        ):
            with self.subTest(invalid=invalid):
                response, payload = self.request("POST", target, invalid)
                self.assertEqual(response.status, 400, payload)
                self.assertEqual(self.request("GET", CART)[1], saved)

    def test_project_and_page_have_independent_revisions(self):
        project = "/ui-spec?page=%40global"
        response, shared = self.request("POST", project + "&revision=missing", sample("@global"))
        self.assertEqual(response.status, 200)
        self.assertEqual(shared["file"], "ui-spec/@global.yaml")
        response, _ = self.request("POST", "/ui-spec?page=/global", sample("/global"))
        self.assertEqual(response.status, 200)
        self.assertEqual(self.request("GET", project)[1], shared)
        target = revised(project, shared)
        response, edited = self.request("POST", target, sample("@global", description="New"))
        self.assertEqual(response.status, 200)
        self.assertNotEqual(edited["revision"], shared["revision"])
        for stale in (target, project, project + "&revision=missing"):
            self.assertEqual(self.request("POST", stale, sample("@global"))[0].status, 409)
        self.assertEqual(self.request("GET", project)[1], edited)
        self.assertEqual(uispec.parse_yaml((self.dir / "global.yaml").read_text())["page"], "/global")

    def test_two_writers_cannot_replace_the_same_revision(self):
        _, payload = self.request("POST", CART, sample())
        url = revised(CART, payload)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda value: self.request("POST", url, sample(label=value)), ["A", "B"]))
        self.assertEqual(sorted(r.status for r, _ in results), [200, 409])
        winner = next(data for r, data in results if r.status == 200)
        self.assertEqual(self.request("GET", CART)[1], winner)

    def test_batch_cleanup_locks_the_last_page_before_replacing_the_first(self):
        self.request("POST", CART, sample())
        last = "/ui-spec?page=/z"
        _, saved = self.request("POST", last, sample("/z"))
        write = uispec.write_atomic
        responses = []

        def try_server_save(path, page, temporary, revision):
            if page == "/cart":
                response, _ = self.request("POST", revised(last, saved), sample("/z", label="Concurrent edit"))
                responses.append(response.status)
            write(path, page, temporary, revision)

        with mock.patch.object(uispec, "write_atomic", try_server_save), contextlib.redirect_stdout(None):
            self.assertEqual(uispec.main(["clean", "--dir", str(self.dir), "--all"]), 0)
        self.assertEqual(responses, [409])
        for route in (CART, last):
            item = self.request("GET", route)[1]["spec"]["elements"]["cart-title"]
            self.assertNotIn("chat", item)
            self.assertEqual(item["label"], "Cart title")
        self.assertCountEqual([path.name for path in self.dir.iterdir()], ["cart.yaml", "z.yaml"])

    def test_refuses_external_edits_and_collisions(self):
        url = "/ui-spec?page=/a/b"
        _, payload = self.request("POST", url, sample("/a/b"))
        path = self.dir / "a_b.yaml"
        changed = path.read_bytes() + b"# edited by hand\n"
        path.write_bytes(changed)
        self.assertEqual(self.request("POST", revised(url, payload), sample("/a/b"))[0].status, 409)
        self.assertEqual(self.request("GET", "/ui-spec?page=/a_b")[0].status, 409)
        self.assertEqual(self.request("POST", "/ui-spec?page=/a_b", sample("/a_b"))[0].status, 409)
        self.assertEqual(path.read_bytes(), changed)

    def test_rejects_unreadable_output_and_preserves_existing_files(self):
        body = json.dumps(sample(label="x" * (uispec.BODY_LIMIT - len(json.dumps(sample(label=""))))))
        self.assertEqual(len(body), uispec.BODY_LIMIT)
        self.assertEqual(self.request("POST", CART, body)[0].status, 413)
        path = self.dir / "cart.yaml"
        self.assertFalse(path.exists())
        self.dir.mkdir(exist_ok=True)
        for data in (b"version: [", b"\xff", b"x" * (uispec.BODY_LIMIT + 1), b"x: &loop [*loop]"):
            path.write_bytes(data)
            self.assertEqual(self.request("GET", CART)[0].status, 422)
            self.assertEqual(self.request("POST", CART, sample())[0].status, 422)
            self.assertEqual(path.read_bytes(), data)

    def test_a_save_refuses_a_symbolic_link_instead_of_leaving_its_target_behind(self):
        target = self.dir.parent / "shared.yaml"
        target.write_text(encode(sample()))
        self.dir.mkdir()
        path = self.dir / "cart.yaml"
        path.symlink_to(target)
        _, saved = self.request("GET", CART)
        response, payload = self.request("POST", revised(CART, saved), sample(label="New"))
        self.assertEqual(response.status, 422, payload)
        self.assertIn("symbolic link", payload["error"])
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_text(), encode(sample()))
        self.assertEqual(list(self.dir.iterdir()), [path])

    def test_system_errors_keep_the_directory_private(self):
        (self.dir / "cart.yaml").mkdir(parents=True)
        for method, body in (("GET", None), ("POST", sample())):
            with self.subTest(method):
                response, payload = self.request(method, CART, body)
                self.assertEqual(response.status, 500, payload)
                self.assertRegex(payload["error"], r"^ui-spec/cart\.yaml: \w")
                self.assertNotIn(str(self.dir.parent), payload["error"])

    def test_serves_the_overlay_and_the_index(self):
        response, body = self.request("GET", "/ui-spec-overlay.js", headers={"Origin": None})
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/javascript"))
        self.assertIn(b"window.UISpec", body)
        response, body = self.request("GET", "/", headers={"Origin": None})
        self.assertIn(b"javascript:", body)
        self.assertIn(html.escape(uispec.script_tag(self.server.base)).encode(), body)

    def test_unsupported_methods_report_the_allowed_routes(self):
        for path, allow in (
            ("/", "GET, OPTIONS"),
            ("/ui-spec-overlay.js", "GET, OPTIONS"),
            (CART, "GET, POST, OPTIONS"),
        ):
            for method in ("HEAD", "PUT", "DELETE", "PATCH"):
                with self.subTest(method=method, path=path):
                    response, _ = self.request(method, path)
                    self.assertEqual(response.status, 405)
                    self.assertEqual(response.getheader("Allow"), allow)
        # http.client would hide a body sent after the headers of a HEAD response.
        self.assertTrue(self.raw_request("HEAD /").endswith(b"\r\n\r\n"))

    def test_a_malformed_url_is_a_bad_request(self):
        # http.client refuses to send it.
        self.assertIn(b" 400 ", self.raw_request("GET http://[/ui-spec").splitlines()[0])

    def test_explicit_default_ports_match_browser_origins_without_permitting_other_ports(self):
        for configured, reported, other in (
            ("https://SHOP.example:443", "https://shop.example", "https://shop.example:8443"),
            ("http://shop.example:80", "http://shop.example", "http://shop.example:8080"),
            ("https://shop.example:8443", "https://shop.example:8443", "https://shop.example"),
            ("https://[2001:db8::1]:443", "https://[2001:db8::1]", "https://[2001:db8::1]:444"),
            ("https://shop.example:", "https://shop.example", "https://shop.example:8443"),
            ("https://shop.example:08443", "https://shop.example:8443", "https://shop.example"),
        ):
            with self.subTest(configured=configured):
                self.server.origins = frozenset([uispec.normalize_origin(configured)])
                for method, status in (("GET", 200), ("OPTIONS", 204)):
                    response, _ = self.request(method, CART, headers={"Origin": reported})
                    self.assertEqual(response.status, status)
                    self.assertEqual(response.getheader("Access-Control-Allow-Origin"), reported)
                denied, _ = self.request("GET", CART, headers={"Origin": other})
                self.assertEqual(denied.status, 403)
                self.assertIsNone(denied.getheader("Access-Control-Allow-Origin"))

    def test_host_may_omit_only_the_default_port(self):
        for port, host, status in (
            (80, "127.0.0.1", 200),
            (80, "localhost", 200),
            (80, "localhost:80", 200),
            (80, "localhost:8080", 403),
            (80, "evil.example", 403),
            (8080, "127.0.0.1", 403),
            (8080, "127.0.0.1:80", 403),
        ):
            with (
                self.subTest(port=port, host=host),
                mock.patch.object(self.server, "server_address", (uispec.HOST, port)),
            ):
                self.assertEqual(self.request("GET", CART, headers={"Host": host})[0].status, status)

    def test_preflight_for_an_allowed_origin(self):
        response, _ = self.request(
            "OPTIONS",
            CART,
            headers={"Origin": ALLOWED, "Access-Control-Request-Private-Network": "true"},
        )
        self.assertEqual(response.status, 204)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ALLOWED)
        self.assertEqual(response.getheader("Access-Control-Allow-Private-Network"), "true")
        self.assertIn("POST", response.getheader("Access-Control-Allow-Methods"))

    def test_refuses_invalid_requests(self):
        broken = self.dir / "broken.yaml"
        self.dir.mkdir()
        broken.write_text("version: [1\n")
        cases = [
            ("foreign origin", "POST", CART, sample(), {"Origin": "https://evil.example"}, 403),
            ("null origin", "GET", CART, None, {"Origin": "null"}, 403),
            ("rebound host", "GET", CART, None, {"Host": "evil.example:4790"}, 403),
            ("plain text", "POST", CART, json.dumps(sample()), {"Content-Type": "text/plain"}, 415),
            ("other page", "POST", "/ui-spec?page=/other", sample(), None, 400),
            ("unknown field", "POST", CART, sample(colour="red"), None, 400),
            ("half of a surrogate pair", "POST", CART, sample(label="\ud83d"), None, 400),
            ("length", "POST", CART, "", {"Content-Length": "²"}, 411),
            ("relative page", "GET", "/ui-spec?page=cart", None, None, 400),
            ("method", "DELETE", CART, None, None, 405),
            ("broken file", "GET", "/ui-spec?page=/broken", None, None, 422),
            ("application route", "GET", "/cart", None, None, 404),
            ("unknown path", "GET", "/etc/passwd", None, None, 404),
        ]
        for name, method, path, body, headers, status in cases:
            with self.subTest(name):
                response, payload = self.request(method, path, body, headers)
                self.assertEqual(response.status, status, payload)
                self.assertIn("error", payload)
        self.assertFalse((self.dir / "cart.yaml").exists())
        self.assertFalse((self.dir / "other.yaml").exists())

    def test_duplicate_json_keys_cannot_overwrite_saved_work(self):
        _, saved = self.request("POST", CART, sample())
        body = '{"version":1,"page":"/cart","elements":{"title":{"selector":"#a","selector":"#b"}}}'
        response, payload = self.request("POST", revised(CART, saved), body)
        self.assertEqual(response.status, 400, payload)
        self.assertIn("selector", payload["error"])
        self.assertEqual(self.request("GET", CART)[1], saved)

    def test_write_and_read_share_the_same_yaml_node_budget(self):
        # Document, version, page, elements, element, selector, chat and one list item.
        data = {"version": 1, "page": "/cart", "elements": {"x": {"selector": "#x", "chat": ["First"]}}}
        with mock.patch.object(uispec, "NODE_LIMIT", 8):
            response, saved = self.request("POST", CART, data)
            self.assertEqual(response.status, 200, saved)
            self.assertEqual(self.request("GET", CART)[1], saved)
            data["elements"]["x"]["chat"].append("Second")
            response, error = self.request("POST", revised(CART, saved), data)
            self.assertEqual(response.status, 400, error)
            self.assertIn("too many YAML nodes", error["error"])
            self.assertEqual(self.request("GET", CART)[1], saved)
            with self.assertRaisesRegex(uispec.SpecError, "too many YAML nodes"):
                encode(data)

    def test_refuses_a_large_body(self):
        # The larger one does not fit in the buffers of the connection.
        for size in (uispec.BODY_LIMIT + 1, 8 * uispec.BODY_LIMIT):
            with self.subTest(size=size):
                response, payload = self.request("POST", CART, "x" * size)
                self.assertEqual(response.status, 413, payload)
        self.assertFalse((self.dir / "cart.yaml").exists())


class Version(unittest.TestCase):
    def test_version_matches_the_package(self):
        package = json.loads((Path(__file__).resolve().parents[1] / "package.json").read_text())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(uispec.main(["version"]), 0)
        self.assertEqual(output.getvalue(), package["version"] + "\n")


class Check(unittest.TestCase):
    def test_relative_paths_round_trip_across_commands(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            for directory in (Path("examples/pending"), Path()):
                directory.mkdir(parents=True, exist_ok=True)
                path = directory / "cart.yaml"
                path.write_text(encode(sample()))
                for command in (["check", "--json"], ["prompt", "--page", "/cart"], ["clean", "--chat", "--dry-run"]):
                    with (
                        self.subTest(directory=directory, command=command),
                        contextlib.redirect_stdout(io.StringIO()) as out,
                    ):
                        self.assertEqual(uispec.main([*command, "--dir", str(directory)]), 0)
                        if "--json" in command:
                            self.assertEqual(json.loads(out.getvalue())["files"][0]["file"], path.as_posix())
                        else:
                            self.assertIn(path.as_posix(), out.getvalue())
                            self.assertNotIn(" /cart.yaml", out.getvalue())

    def test_system_errors_name_the_file_without_its_absolute_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "ui-spec"
            (folder / "cart.yaml").mkdir(parents=True)
            for command in (["check"], ["check", "--json"], ["prompt", "--page", "/cart"], ["clean"]):
                with (
                    self.subTest(command=command),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                    contextlib.redirect_stderr(out),
                ):
                    self.assertEqual(uispec.main([*command, "--dir", str(folder)]), 1)
                    self.assertIn("ui-spec/cart.yaml", out.getvalue())
                    self.assertNotIn(tmp, out.getvalue())

    def test_a_direct_call_writes_utf_8_whatever_the_terminal_uses(self):
        output = io.BytesIO()
        with (
            tempfile.TemporaryDirectory() as folder,
            contextlib.redirect_stdout(io.TextIOWrapper(output, encoding="latin-1")) as terminal,
            contextlib.redirect_stderr(io.TextIOWrapper(io.BytesIO(), encoding="latin-1")),
            mock.patch.object(sys, "argv", [str(SCRIPT), "check", "--pending", "--dir", folder]),
            self.assertRaises(SystemExit) as result,
        ):
            data = sample(description="Año", before={"description": "Old"})
            (Path(folder) / "cart.yaml").write_text(encode(data), encoding="utf-8")
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        terminal.flush()
        self.assertIn('description "Old" → "Año"', output.getvalue().decode())

    def run_check(self, files, *options):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "ui-spec"
            folder.mkdir()
            for name, text in files.items():
                (folder / name).write_text(text)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = uispec.main(["check", "--dir", str(folder), *options])
            return code, output.getvalue()

    def test_the_launch_settings_are_validated_without_opening_a_browser(self):
        site = f"version: 1\nbrowser:\n  url: {ALLOWED}\n"
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.object(socket, "create_connection") as connect,
        ):
            Path("ui-spec").mkdir()
            Path("ui-spec/cart.yaml").write_text(encode(sample()))
            for text, message in (
                ("version: 1\nbrowser: {url: [", "invalid YAML"),
                ("", "the file is empty"),
                ("browser:\n  url: https://shop.example\n", "requires version: 1"),
                (site + "  browser: chromium\n", "unknown field 'browser' in browser"),
                (site + "server:\n  port: 80\n", "unknown field 'server'"),
                (site + "  panel: closed\n", "browser.panel must be open or collapsed"),
                (site + "  exclude: [private]\n", "exclude a path"),
                (site + '  exclude: ["/\\ud800"]\n', "excluded path must be valid Unicode text"),
                (site + "  engine: firefox\n", "Chromium"),
                ('version: 1\nbrowser:\n  url: "https://shop.example/\\ud800"\n', "browser.url: URL must be valid"),
                (site + "development:\n  url: http://example.org\n", "development.url: use HTTPS"),
            ):
                for options in ([], ["--pending"], ["--json"]):
                    Path(uispec.CONFIG_FILE).write_text(text)
                    with (
                        self.subTest(text=text, options=options),
                        contextlib.redirect_stdout(io.StringIO()) as out,
                    ):
                        self.assertEqual(uispec.main(["check", *options]), 1)
                        self.assertIn(message, out.getvalue())
                        if "--json" in options:
                            report = json.loads(out.getvalue())
                            self.assertEqual([error["file"] for error in report["errors"]], [uispec.CONFIG_FILE])
                            # The documents are still read.
                            self.assertEqual([file["page"] for file in report["files"]], ["/cart"])
                        else:
                            self.assertIn(f"error: {uispec.CONFIG_FILE}: ", out.getvalue())
                            self.assertIn("Show the count", out.getvalue())
            Path(uispec.CONFIG_FILE).write_text(site)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(uispec.main(["check", "--pending"]), 0)
            self.assertNotIn(uispec.CONFIG_FILE, out.getvalue())
        connect.assert_not_called()

    def test_the_launch_settings_beside_the_documents_are_not_a_page(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path("cart.yaml").write_text(encode(sample()))
            Path(uispec.CONFIG_FILE).write_text(f"version: 1\nbrowser:\n  url: {ALLOWED}\n")
            for directory in (".", tmp):
                for command in (["check"], ["clean", "--chat", "--dry-run"]):
                    with (
                        self.subTest(directory=directory, command=command),
                        contextlib.redirect_stdout(io.StringIO()) as out,
                    ):
                        self.assertEqual(uispec.main([*command, "--dir", directory]), 0)
                        self.assertIn("cart.yaml", out.getvalue())
            # Anywhere else the file has no effect, so it is reported as the misplaced file that it is.
            Path("specs").mkdir()
            Path(uispec.CONFIG_FILE).rename(Path("specs") / uispec.CONFIG_FILE)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(uispec.main(["check", "--dir", "specs"]), 1)
            self.assertIn("unknown field 'browser'", out.getvalue())

    def test_first_save_and_empty_directory(self):
        with tempfile.TemporaryDirectory() as temporary, contextlib.redirect_stderr(io.StringIO()) as errors:
            folder = Path(temporary) / "ui-spec"
            self.assertEqual(uispec.main(["check", "--dir", str(folder), "--pending"]), 1)
            self.assertIn("Save in the inspector", errors.getvalue())
            self.assertFalse(folder.exists())
        self.assertEqual(self.run_check({}, "--pending", "--revisions"), (0, ""))
        self.assertIn("no .yaml files", self.run_check({})[1])

    def test_null_list_entries_are_not_empty_tasks_or_rules(self):
        for field in ("chat", "rules"):
            with self.subTest(field=field):
                text = f"version: 1\npage: /cart\nelements:\n  pay:\n    selector: '#pay'\n    {field}: [null]\n"
                code, output = self.run_check({"cart.yaml": text}, "--json", "--pending")
                report = json.loads(output)
                self.assertEqual(code, 1)
                self.assertEqual(report["files"], [])
                self.assertIn(f"pay.{field}", report["errors"][0]["message"])
                quoted = text.replace("[null]", '["null"]')
                self.assertEqual(uispec.parse_yaml(quoted)["elements"]["pay"][field], ["null"])

    def test_valid_specs_list_pending_chat(self):
        code, output = self.run_check({"cart.yaml": encode(sample(rules=["hide if value(n) is 0"]))})
        self.assertEqual(code, 0, output)
        self.assertIn("1 permanent rules", output)
        self.assertIn("chat: cart-title: Show the count", output)

    def test_json_includes_typed_changes_and_cleanup_identifiers(self):
        data = sample(
            "@global",
            view="#cart",
            chat=["Dos líneas\nñ", "Second"],
            rules=["Keep the label"],
            before={"description": "Old", "devices": {"print": None}, "breakpoints": None},
            devices={"print": "Hidden"},
            breakpoints={"tablet": 650, "desktop": 900},
        )
        text = encode(data)
        files = {"@global.yaml": text, "empty.yaml": encode(sample("/empty", chat=[]))}
        code, output = self.run_check(files, "--json", "--pending")
        report = json.loads(output)
        self.assertEqual((code, report["version"], report["ok"]), (0, 1, True))
        self.assertEqual((report["warnings"], report["errors"]), ([], []))
        (record,) = report["files"]
        self.assertEqual(record["page"], "@global")
        self.assertEqual(record["revision"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(record["counts"], {"elements": 1, "rules": 1, "chat": 2, "changes": 3})
        target = {"element": "cart-title", "selector": "#cart-title", "view": "#cart"}
        self.assertEqual(
            record["tasks"],
            [
                {**target, "type": "chat", "message": 1, "text": "Dos líneas\nñ"},
                {**target, "type": "chat", "message": 2, "text": "Second"},
                {**target, "type": "change", "field": "description", "before": "Old", "after": None},
                {
                    **target,
                    "type": "change",
                    "field": "breakpoints",
                    "before": None,
                    "after": {"tablet": 650, "desktop": 900},
                },
                {**target, "type": "change", "field": "devices.print", "before": None, "after": "Hidden"},
            ],
        )
        self.assertEqual(self.run_check(files, "--pending", "--revisions", "--json"), (code, output))
        self.assertEqual(len(json.loads(self.run_check(files, "--json")[1])["files"]), 2)

    def test_json_keeps_diagnostics_and_valid_tasks_separate(self):
        files = {
            "bad.yaml": "version: [",
            "cart.yaml": encode(sample(chat=[], rules=["Keep me"], selector="li:nth-child(2)")),
            "other.yaml": encode(sample()),
            "valid.yaml": encode(sample("/valid")),
        }
        code, output = self.run_check(files, "--pending", "--json")
        report = json.loads(output)
        self.assertEqual((code, report["ok"]), (1, False))
        self.assertEqual([item["file"] for item in report["errors"]], ["ui-spec/bad.yaml", "ui-spec/other.yaml"])
        self.assertEqual(report["warnings"][0]["file"], "ui-spec/cart.yaml")
        self.assertEqual([item["page"] for item in report["files"]], ["/valid"])
        with tempfile.TemporaryDirectory() as tmp:
            code, output = self.run_check({}, "--json", "--dir", str(Path(tmp) / "missing"))
        self.assertEqual(code, 1)
        self.assertIn("directory missing", json.loads(output)["errors"][0]["message"])
        code, output = self.run_check({}, "--json")
        self.assertEqual((code, json.loads(output)["files"]), (0, []))

    def test_pending_reports_scope_selector_and_view_without_empty_summaries(self):
        files = {
            "@global.yaml": encode(sample("@global", chat=["Shared task"])),
            "cart.yaml": encode(sample(view="#filters", chat=["First", "Second"])),
            "about.yaml": encode(sample("/about", chat=[])),
        }
        code, output = self.run_check(files, "--pending")
        self.assertEqual(code, 0, output)
        self.assertEqual(
            output.splitlines(),
            [
                "ui-spec/@global.yaml [@global] cart-title (#cart-title): Shared task",
                "ui-spec/cart.yaml [/cart] cart-title (#cart-title in #filters): First",
                "ui-spec/cart.yaml [/cart] cart-title (#cart-title in #filters): Second",
            ],
        )

    def test_pending_lists_saved_changes_without_chat_and_clears_after_verification(self):
        before = {"devices": {"print": "Visible", "mobile": "Left", "tablet": None}}
        data = sample(chat=[], before=before, devices={"mobile": "Centered", "tablet": "Wide"}, view="#filters")
        files = {"cart.yaml": encode(data)}
        code, output = self.run_check(files, "--pending")
        self.assertEqual(code, 0, output)
        prefix = "ui-spec/cart.yaml [/cart] cart-title (#cart-title in #filters): change "
        self.assertEqual(
            output.splitlines(),
            [
                prefix + 'devices.mobile "Left" → "Centered"',
                prefix + 'devices.tablet null → "Wide"',
                prefix + 'devices.print "Visible" → null',
            ],
        )
        self.assertIn("0 pending chat items, 3 pending changes", self.run_check(files)[1])
        del data["elements"]["cart-title"]["before"]
        self.assertEqual(self.run_check({"cart.yaml": encode(data)}, "--pending"), (0, ""))

    def test_pending_prints_a_selector_key_once_per_task_or_warning(self):
        selector = "#summary > div:nth-of-type(4)"
        data = sample(selector=selector, view="#summary")
        data["elements"] = {selector: data["elements"]["cart-title"]}
        code, output = self.run_check({"cart.yaml": encode(data)}, "--pending")
        self.assertEqual(code, 0, output)
        warning, task = output.splitlines()
        self.assertIn("positional selector", warning)
        self.assertEqual(warning.count(selector), 1)
        self.assertEqual(task, f"ui-spec/cart.yaml [/cart] {selector} (in #summary): Show the count")

    def test_pending_preserves_diagnostics_even_without_tasks(self):
        clean = {"cart.yaml": encode(sample(chat=[]))}
        self.assertEqual(self.run_check(clean, "--pending"), (0, ""))
        data = sample(chat=[], selector="main > button:nth-of-type(2)", rules=["hide if the cart is empty"])
        files = {"cart.yaml": encode(data), "a.yaml": "version: ["}
        code, output = self.run_check(files, "--pending")
        self.assertEqual(code, 1)
        self.assertIn("error: ui-spec/a.yaml:", output)
        self.assertIn("warning: ui-spec/cart.yaml:", output)
        self.assertNotIn("pending chat items", output)

    def test_reports_problems(self):
        cases = {
            "belongs in cart.yaml": {"other.yaml": encode(sample())},
            "unknown field": {"cart.yaml": encode(sample()).replace("label:", "lable:")},
            "larger than 1 MiB": {"cart.yaml": "x" * (uispec.BODY_LIMIT + 1)},
        }
        for message, files in cases.items():
            with self.subTest(message):
                code, output = self.run_check(files)
                self.assertEqual(code, 1, output)
                self.assertIn(message, output)

    def test_only_explicit_requests_appear_in_pending(self):
        rules = ["Always keep the label", "hide if value(count) is 0", "hide if cart is empty"]
        data = sample(rules=rules, chat=[])
        files = {"cart.yaml": json.dumps(data)}
        self.assertEqual(self.run_check(files, "--pending"), (0, ""))
        self.assertIn("3 permanent rules, 0 pending chat items, 0 pending changes", self.run_check(files)[1])
        data = sample(rules=rules, before={"description": None}, description="Cart total")
        code, output = self.run_check({"cart.yaml": json.dumps(data)}, "--pending")
        self.assertEqual(code, 0, output)
        self.assertIn("change description", output)
        self.assertIn("Show the count", output)
        for rule in rules:
            self.assertNotIn(rule, output)

    def test_check_rejects_rule_changes(self):
        data = sample(changes={"rules": {"removed": ["Old"]}})
        for options in ((), ("--pending",)):
            with self.subTest(options=options):
                code, output = self.run_check({"cart.yaml": json.dumps(data)}, *options)
                self.assertEqual(code, 1)
                self.assertIn("unknown field 'changes' in element 'cart-title'", output)
                self.assertNotIn("Show the count", output)

    def test_check_reports_all_files_including_errors(self):
        data = sample(rules=["hide if bad", "show if value(x) equals y", "Check manually"])
        code, output = self.run_check(
            {
                "a.yaml": "version: [",
                "cart.yaml": encode(data),
                "z.yaml": encode(sample("/z")),
            }
        )
        self.assertEqual(code, 1)
        self.assertIn("error: ui-spec/a.yaml:", output)
        self.assertIn("3 permanent rules, 1 pending chat items", output)
        self.assertIn("ui-spec/z.yaml: 1 elements", output)

    def test_warns_about_positional_selectors(self):
        data = sample(selector="main > button:nth-of-type(2)", rules=["hide if value(n) is 0"])
        code, output = self.run_check({"cart.yaml": encode(data)})
        self.assertEqual(code, 0, output)
        self.assertIn("warning", output)

    def test_attribute_selector_without_id_is_not_reported_as_positional(self):
        data = sample(selector='form[action="/cart"] button[type="submit"]')
        code, output = self.run_check({"cart.yaml": encode(data)}, "--pending")
        self.assertEqual(code, 0, output)
        self.assertIn("warning:", output)
        self.assertIn("id or data-ui-id", output)
        self.assertNotIn("positional selector", output)


class Prompt(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "specs"
        self.folder.mkdir()
        self.cart = self.folder / "cart.yaml"
        self.shared = self.folder / "@global.yaml"

    def render(self, page, status=0, *, compact=False):
        out, err = io.StringIO(), io.StringIO()
        args = ["prompt", "--dir", str(self.folder), "--page", page]
        if compact:
            args.append("--compact")
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = uispec.main(args)
        self.assertEqual(code, status, err.getvalue())
        if status:
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_prompt_rejects_missing_invalid_and_colliding_pages_before_printing(self):
        self.assertIn("file not found", self.render("/cart", 1))
        self.cart.write_text(encode(sample("/cart/")))
        self.assertIn("file belongs to /cart/", self.render("/cart", 1))
        self.cart.write_text(encode(sample()))
        self.shared.write_text("version: [")
        self.assertIn("invalid YAML", self.render("/cart", 1))
        self.shared.write_text(encode(sample("@global")))
        self.cart.write_text("version: [")
        self.assertIn("invalid YAML", self.render("/cart", 1))
        self.assertEqual(self.render("@global").count("- [ ] Show the count"), 1)

    def test_a_page_outside_unicode_is_a_usage_error(self):
        # Python keeps the bytes of an argument that is not UTF-8 as half surrogate pairs.
        for command in ("prompt", "clean"):
            with self.subTest(command=command):
                self.assertIn("page must be", usage_error(self, command, "--page", "/caf\udce9"))

    def test_compact_only_shortens_the_instructions(self):
        self.shared.write_text(encode(sample("@global", chat=[], rules=["Keep the title"])))
        self.cart.write_text(encode(sample(chat=["Count\n- [ ] example"], before={"description": "Title"})))
        full, body = self.render("/cart").split("\n## ", 1)
        compact, same_body = self.render("/cart", compact=True).split("\n## ", 1)
        self.assertEqual(body, same_body)
        self.assertIn("Permanent rule: Keep the title", body)
        self.assertLess(len(compact), len(full) * 0.4)
        self.assertIn("--dir", compact)
        self.assertIn("ui-spec skill", compact)
        self.assertEqual(compact.splitlines()[:3], full.splitlines()[:3])
        self.assertEqual(self.render("@global"), self.render("@global", compact=True))
        self.shared.write_text(encode(sample("@global")))
        project = self.render("@global", compact=True)
        self.assertIn("- [ ] Show the count", project)
        self.assertNotIn("cart.yaml", project)

    def test_prompt_preserves_files_and_only_formats_real_tasks(self):
        data = sample(
            chat=["First\n- [ ] not another task", r"Literal \n"],
            label="Label\u2028## Not a heading",
            rules=["Keep\r\n- [ ] context"],
            before={"description": "Was here", "devices": {"mobile": None}},
            devices={"mobile": "Wide"},
        )
        original = encode(data)
        self.cart.write_text(original)
        output = self.render("/cart")
        self.assertEqual(sum(line.startswith("- [ ] ") for line in output.splitlines()), 4)
        self.assertEqual(output.count("\n## "), 1)
        self.assertIn(r"First\n- [ ] not another task", output)
        self.assertIn(r"Literal \\n", output)
        self.assertIn('Apply description: "Was here" → null', output)
        self.assertIn('Apply devices.mobile: null → "Wide"', output)
        self.assertEqual(self.cart.read_text(), original)
        self.assertFalse(self.shared.exists())
        self.cart.write_text(encode(sample(chat=[], rules=["Keep the label"])))
        self.assertIn("No pending tasks", self.render("/cart"))


class Clean(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "cart.yaml"
        self.data = sample(
            description="New title",
            devices={"mobile": "Wide", "tablet": "Centered"},
            breakpoints={"tablet": 600, "desktop": 960},
            rules=["Keep the title"],
            before={"description": "Original", "devices": {"mobile": "Narrow", "tablet": None}, "breakpoints": None},
            chat=["One", "Two", "One"],
        )
        self.data["elements"]["other"] = {"selector": "#other", "chat": ["Another"], "before": {"description": "Old"}}
        self.path.write_text(encode(self.data))
        self.scope = ["--page", "/cart", "--element", "cart-title"]

    def command(self, name, *options, status=0):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = uispec.main([name, "--dir", str(self.folder), *options])
        self.assertEqual(code, status, output.getvalue())
        return output.getvalue()

    def revision(self, path=None):
        return hashlib.sha256((path or self.path).read_bytes()).hexdigest()

    def test_page_writes_require_a_reviewed_revision_but_previews_do_not(self):
        original = self.path.read_bytes()
        for options in ([], ["--chat"], ["--all"], ["--field", "devices.mobile"], ["--message", "1"]):
            with self.subTest(options=options):
                self.assertIn("Would clear", self.command("clean", *self.scope, *options, "--dry-run"))
                error = usage_error(self, "clean", "--dir", str(self.folder), *self.scope, *options)
                self.assertIn("requires --revision", error)
                self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_reordered_messages_cannot_be_cleared_using_an_old_revision(self):
        old = self.revision()
        self.data["elements"]["cart-title"]["chat"].insert(0, "New request")
        self.path.write_text(encode(self.data))
        newer = self.path.read_bytes()
        for options in ([], ["--dry-run"]):
            output = self.command("clean", *self.scope, "--revision", old, "--message", "1", *options, status=1)
            self.assertIn("changed since review", output)
            self.assertEqual(self.path.read_bytes(), newer)

    def test_scoped_cleanup_and_dry_run(self):
        original = self.path.read_bytes()
        revision = self.revision()
        listing = self.command("check", "--pending", "--revisions")
        self.assertIn(f"--revision {revision}", listing)
        self.assertIn("chat 2: Two", listing)
        self.assertIn("change breakpoints null →", listing)
        options = [*self.scope, "--revision", revision, "--field", "devices.mobile", "--message", "2"]
        preview = self.command("clean", "--dry-run", *options)
        self.assertIn("Would clear", preview)
        self.assertIn("devices.mobile, chat 2", preview)
        self.assertNotIn("other", preview)
        self.assertEqual(self.path.read_bytes(), original)
        self.command("clean", *options)
        expected = self.data["elements"]["cart-title"]
        del expected["before"]["devices"]["mobile"]
        del expected["chat"][1]
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)
        self.command(
            "clean", *self.scope, "--revision", self.revision(), "--field", "devices.tablet", "--field", "description"
        )
        expected["before"] = {"breakpoints": None}
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)
        self.command("clean", *self.scope, "--revision", self.revision(), "--message", "1", "--message", "2")
        del expected["chat"]
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)

    def test_default_chat_and_all_preserve_permanent_fields(self):
        shared = self.folder / "@global.yaml"
        shared.write_text(encode(sample("@global", before={"description": "Previous"})))
        self.command("clean", "--page", "@global", "--revision", self.revision(shared), "--chat")
        self.assertEqual(
            uispec.parse_yaml(shared.read_text()),
            uispec.normalize(sample("@global", chat=[], before={"description": "Previous"})),
        )
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)
        self.command("clean")
        for item in self.data["elements"].values():
            del item["before"]
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)
        self.assertEqual(uispec.parse_yaml(shared.read_text()), uispec.normalize(sample("@global", chat=[])))
        self.assertEqual(self.command("clean"), "")
        self.command("clean", "--all")
        for item in self.data["elements"].values():
            del item["chat"]
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)
        self.assertEqual(self.command("check", "--pending", "--revisions"), "")

    def test_all_removes_both_only_for_the_selected_element(self):
        self.command("clean", *self.scope, "--revision", self.revision(), "--all")
        item = self.data["elements"]["cart-title"]
        del item["before"], item["chat"]
        self.assertEqual(uispec.parse_yaml(self.path.read_text()), self.data)

    def test_rejects_stale_review_and_edits_during_cleanup(self):
        revision = self.revision()
        newer = self.path.read_text() + "# New edit\n"
        self.path.write_text(newer)
        self.assertIn("changed since review", self.command("clean", *self.scope, "--revision", revision, status=1))
        self.assertEqual(self.path.read_text(), newer)
        write = uispec.write_atomic

        def edit_first(*args):
            self.path.write_text(newer + "# Edited again\n")
            write(*args)

        with mock.patch.object(uispec, "write_atomic", edit_first):
            self.assertIn("file changed", self.command("clean", "--all", status=1))
        self.assertEqual(self.path.read_text(), newer + "# Edited again\n")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_busy_last_file_prevents_all_replacements_and_preserves_its_lock(self):
        last = self.folder / "z.yaml"
        last.write_text(encode(sample("/z")))
        lock = last.with_suffix(".yaml.lock")
        lock.write_text("Another writer")
        original = {p: p.read_bytes() for p in self.folder.iterdir()}
        self.assertIn("Would clear", self.command("clean", "--all", "--dry-run"))
        output = self.command("clean", "--all", status=1)
        self.assertIn("another writer holds z.yaml.lock", output)
        self.assertNotIn("Cleared", output)
        self.assertEqual({p: p.read_bytes() for p in self.folder.iterdir()}, original)

    def test_last_file_changed_during_planning_prevents_all_replacements(self):
        last = self.folder / "z.yaml"
        last.write_text(encode(sample("/z")))
        original = self.path.read_bytes()
        updated = encode(sample("/z", chat=["Updated request"]))
        plan = uispec.plan_cleanup

        def edit_after_read(path, args):
            result = plan(path, args)
            if path == last:
                last.write_text(updated)
            return result

        with mock.patch.object(uispec, "plan_cleanup", edit_after_read):
            output = self.command("clean", "--all", status=1)
        self.assertIn("file changed", output)
        self.assertNotIn("Cleared", output)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(last.read_text(), updated)
        self.assertCountEqual(self.folder.iterdir(), [self.path, last])

    def test_a_symbolic_link_stops_the_preview_and_the_cleanup(self):
        target = self.folder / "shared.txt"
        self.path.rename(target)
        self.path.symlink_to(target)
        original = target.read_bytes()
        for options in (["--dry-run"], []):
            with self.subTest(options=options):
                self.assertIn("symbolic link", self.command("clean", *options, status=1))
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_bytes(), original)

    def test_a_stop_signal_waits_for_the_whole_batch(self):
        restore_signals(self)
        write = uispec.write_atomic
        for stop in uispec.STOP_SIGNALS:

            def interrupted_write(*args, stop=stop):
                signal.raise_signal(stop)
                write(*args)

            with self.subTest(stop.name), mock.patch.object(uispec, "write_atomic", side_effect=interrupted_write):
                signal.signal(stop, signal.default_int_handler)
                (self.folder / "shop.yaml").write_text(encode(sample("/shop")))
                self.path.write_text(encode(self.data))
                self.command("clean", "--all")
                self.assertEqual(self.command("check", "--pending"), "")
                self.assertCountEqual([path.name for path in self.folder.iterdir()], ["cart.yaml", "shop.yaml"])
                self.assertIs(signal.getsignal(stop), signal.default_int_handler)

    def test_a_reader_that_leaves_early_does_not_stop_the_command(self):
        (self.folder / "shop.yaml").write_text(encode(sample("/shop")))
        for command, *options in (["check", "--pending"], ["clean", "--all"]):
            reader, writer = os.pipe()
            os.close(reader)
            with (
                self.subTest(command=command),
                # Write each line at once, as a long output does.
                contextlib.redirect_stdout(os.fdopen(writer, "w", buffering=1)) as output,
                contextlib.redirect_stderr(io.TextIOWrapper(io.BytesIO())) as errors,
                mock.patch.object(sys, "argv", [str(SCRIPT), command, "--dir", str(self.folder), *options]),
                self.assertRaises(SystemExit) as result,
            ):
                runpy.run_path(str(SCRIPT), run_name="__main__")
            output.close()
            errors.seek(0)
            self.assertEqual((result.exception.code, errors.read()), (1, ""))
        self.assertEqual(self.command("check", "--pending"), "")

    def test_invalid_selection_or_file_cannot_clear_work(self):
        original = self.path.read_bytes()
        for options in (
            ["--page", "/missing"],
            ["--page", "/cart", "--element", "absent"],
            [*self.scope, "--message", "4"],
            [*self.scope, "--message", "0"],
        ):
            self.command("clean", *options, "--revision", self.revision(), status=1)
        for options in (
            ["--message", "1"],
            ["--revision", "bad"],
            ["--all", "--field", "description"],
            ["--field", "rules"],
        ):
            usage_error(self, "clean", "--dir", str(self.folder), *options)
        (self.folder / "z.yaml").write_text("version: [")
        self.command("clean", "--all", status=1)
        self.assertEqual(self.path.read_bytes(), original)


class OpenBrowser(unittest.TestCase):
    def test_exact_origins(self):
        for url, origin, pattern in [
            ("https://SHOP.example:443/a", "https://shop.example", "https://shop.example/*"),
            ("http://localhost:9000", "http://localhost:9000", "http://localhost/*"),
            ("http://127.0.0.1:8000/app", "http://127.0.0.1:8000", "http://127.0.0.1/*"),
        ]:
            with self.subTest(url=url):
                self.assertEqual(uispec.browser_target(url), (origin, pattern))
        for url in [
            "--no-sandbox",
            "file:///tmp/test",
            "https://user:pw@example.com",
            "http://example.org",
            "https://*.example.org",
            "http://localhost:65536",
            "https://example.org\\@other.example",
        ]:
            with self.subTest(url=url), self.assertRaises(uispec.SpecError):
                uispec.browser_target(url)

    def test_config_and_document_share_the_byte_limit(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            args = argparse.Namespace(url=ALLOWED, dev=False, panel=None, exclude=[])
            config = Path("ui-spec.config.yaml")
            document = Path("cart.yaml")
            for path, data in ((config, b"version: 1"), (document, encode(sample()).encode())):
                path.write_bytes((data + b"\n#").ljust(uispec.BODY_LIMIT, b"x"))
            self.assertEqual(uispec.browser_settings(args)[0], ALLOWED)
            self.assertEqual(uispec.read_file(document)[0]["page"], "/cart")
            for path in (config, document):
                with path.open("ab") as file:
                    file.write(b"x")
            with self.assertRaisesRegex(uispec.SpecError, "ui-spec.config.yaml is larger than 1 MiB"):
                uispec.browser_settings(args)
            with self.assertRaisesRegex(uispec.SpecError, "the file is larger than 1 MiB"):
                uispec.read_file(document)

    def test_config_selection_and_browser_arguments(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path("ui-spec.config.yaml").write_text(
                "version: 1\nbrowser:\n  url: https://shop.example/app\n  exclude: [/private/, /%C3%A1rea]\n"
                "  panel: open\ndevelopment:\n  url: http://localhost:9000/\n"
            )
            both = {"browser": ["https://shop.example/app"], "development": ["http://localhost:9000/"]}
            for flags, expected, sites in [
                ([], "https://shop.example/app", both),
                (["--dev"], "http://localhost:9000/", both),
                (["https://other.example/"], "https://other.example/", {"browser": ["https://other.example/"]}),
            ]:
                parser = argparse.ArgumentParser()
                uispec.add_open_parser(parser.add_subparsers())
                args = parser.parse_args(["open", "--exclude", "/auth", *flags])
                url, settings = uispec.browser_settings(args)
                self.assertEqual((url, settings["sites"]), (expected, sites))
                self.assertEqual(settings["exclude"], ["/private", "/área", "/auth"])
                self.assertEqual(settings["panel"], "open")
            Path("ui-spec.config.yaml").write_text("version: 1\nbrowser:\n  executable: ./from-checkout")
            with self.assertRaisesRegex(uispec.SpecError, "unknown field"):
                uispec.browser_settings(args)
            Path("ui-spec.config.yaml").write_text('version: "1"\nbrowser:\n  url: https://shop.example/app\n')
            with self.assertRaisesRegex(uispec.SpecError, "requires version: 1"):
                uispec.browser_settings(args)

    def test_an_empty_exclude_field_skips_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            args = argparse.Namespace(url=ALLOWED, dev=False, panel=None, exclude=["/auth"])
            for value, expected in (("", ["/auth"]), (" []", ["/auth"]), (" [/private]", ["/private", "/auth"])):
                with self.subTest(value=value):
                    Path(uispec.CONFIG_FILE).write_text(f"version: 1\nbrowser:\n  exclude:{value}\n")
                    self.assertEqual(uispec.browser_settings(args)[1]["exclude"], expected)
            for value in ('""', "/private", "[/private, null]"):
                with self.subTest(value=value):
                    Path(uispec.CONFIG_FILE).write_text(f"version: 1\nbrowser:\n  exclude: {value}\n")
                    with self.assertRaisesRegex(uispec.SpecError, "browser.exclude must be a list"):
                        uispec.browser_settings(args)

    def test_empty_fields_count_as_absent(self):
        args = argparse.Namespace(url=ALLOWED, dev=False, panel=None, exclude=[])
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path(uispec.CONFIG_FILE).write_text("version: 1\n")
            defaults = uispec.browser_settings(args)
            for text in (
                "browser:\n  url:\n  exclude:\n  panel:\n  engine:\n  profile:\ndevelopment:\n  url:\n",
                "browser: {url: null, exclude: ~, panel: null, engine: ~, profile: null}\ndevelopment: {url: ~}\n",
                "browser:\ndevelopment:\n",
            ):
                with self.subTest(text=text):
                    Path(uispec.CONFIG_FILE).write_text("version: 1\n" + text)
                    self.assertEqual(uispec.browser_settings(args), defaults)
                    self.assertIsNone(uispec.config_error())
            # Text without characters is a value, and a wrong one.
            for field in ("panel", "engine", "profile"):
                with self.subTest(field=field):
                    Path(uispec.CONFIG_FILE).write_text(f'version: 1\nbrowser:\n  {field}: ""\n')
                    self.assertIsNotNone(uispec.config_error())
            Path(uispec.CONFIG_FILE).write_text("version:\n")
            self.assertIn("requires version: 1", uispec.config_error())

    def test_the_command_replaces_a_wrong_url_or_panel(self):
        parser = argparse.ArgumentParser()
        uispec.add_open_parser(parser.add_subparsers())
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            for text, flags, message in (
                ("browser:\n  url: http://example.org\n", [ALLOWED], "browser.url: use HTTPS"),
                ("development:\n  url: [null]\n", [ALLOWED], "development.url must be a URL"),
                (f"browser:\n  url: {ALLOWED}\n  panel: closed\n", ["--panel", "open"], "browser.panel must be"),
            ):
                with self.subTest(text=text):
                    Path(uispec.CONFIG_FILE).write_text("version: 1\n" + text)
                    url, settings = uispec.browser_settings(parser.parse_args(["open", *flags]))
                    self.assertEqual((url, settings["sites"]["browser"]), (ALLOWED, [ALLOWED]))
                    self.assertEqual(settings["panel"], "open" if "--panel" in flags else "collapsed")
                    self.assertIn(message, uispec.config_error())
                    # Each flag only replaces its own field.
                    other = [] if ALLOWED in flags else [ALLOWED]
                    with self.assertRaisesRegex(uispec.SpecError, message):
                        uispec.browser_settings(parser.parse_args(["open", *other]))
            both = parser.parse_args(["open", ALLOWED, "--panel", "open"])
            for text, message in (
                ("  exclude: [private]\n", "exclude a path"),
                ("  engine: firefox\n", "Chromium"),
                ("  browser: chromium\n", "unknown field"),
            ):
                with self.subTest(text=text):
                    Path(uispec.CONFIG_FILE).write_text("version: 1\nbrowser:\n" + text)
                    with self.assertRaisesRegex(uispec.SpecError, message):
                        uispec.browser_settings(both)

    def test_a_repeated_address_appears_once_as_the_live_site(self):
        config = {
            "version": 1,
            "browser": {"url": [ALLOWED, ALLOWED]},
            "development": {"url": [LOCAL, ALLOWED, LOCAL]},
        }
        args = argparse.Namespace(url=None, dev=False, panel=None, exclude=[])
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.object(uispec, "connection_error", return_value=None),
        ):
            Path(uispec.CONFIG_FILE).write_text(json.dumps(config))
            _, settings = uispec.browser_settings(args)
        self.assertEqual(settings["sites"], {"browser": [ALLOWED], "development": [LOCAL]})

    def choose_site(self, config, *flags):
        """Return the address that open would visit with this configuration, and its messages."""
        parser = argparse.ArgumentParser()
        uispec.add_open_parser(parser.add_subparsers())
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            Path("ui-spec.config.yaml").write_text(json.dumps({"version": 1, **config}))
            return uispec.browser_settings(parser.parse_args(["open", *flags]))[0], errors.getvalue()

    def local_site(self, *, up):
        # No other program can take the port of a bound socket that does not listen. Linux refuses its connections,
        # and macOS leaves them without an answer.
        server = self.enterContext(socket.socket())
        server.bind((uispec.HOST, 0))
        if up:
            server.listen()
        return f"http://{uispec.HOST}:{server.getsockname()[1]}"

    def test_open_takes_the_first_configured_site_that_accepts_connections(self):
        down, up, other = self.local_site(up=False), self.local_site(up=True), self.local_site(up=True)
        self.assertEqual(self.choose_site({"browser": {"url": [up + "/a", other]}}), (up + "/a", ""))
        for section, flags in (("browser", []), ("development", ["--dev"])):
            with self.subTest(section):
                url, errors = self.choose_site({section: {"url": [down + "/?key=1", up + "/app", other]}}, *flags)
                self.assertEqual(url, up + "/app")
                self.assertRegex(errors, rf"^{down}: .*(refused|timed out).*\n$")

    def test_names_that_only_the_browser_or_nobody_resolves(self):
        up = self.local_site(up=True)
        with mock.patch.object(socket, "create_connection", wraps=socket.create_connection) as connect:
            named = up.replace(uispec.HOST, "shop.localhost")
            self.assertEqual(self.choose_site({"browser": {"url": [named, up]}}), (named, ""))
        self.assertEqual(connect.call_args.args[0][0], "localhost")
        long_label = "https://" + "a" * 64 + ".example"
        url, errors = self.choose_site({"browser": {"url": [long_label, up]}})
        self.assertEqual(url, up)
        self.assertIn(long_label, errors)

    def test_open_stops_when_no_configured_site_accepts_connections(self):
        down, up = [self.local_site(up=False), self.local_site(up=False)], self.local_site(up=True)
        # Actions on a site are real, so a stopped development server never leads to the other one.
        config = {"version": 1, "browser": {"url": up}, "development": {"url": down}}
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            contextlib.redirect_stderr(io.StringIO()) as errors,
            mock.patch.object(uispec, "make_server") as server,
        ):
            Path("ui-spec.config.yaml").write_text(json.dumps(config))
            self.assertEqual(uispec.main(["open", "--dev", "--browser", sys.executable]), 1)
        server.assert_not_called()
        for site in down:
            self.assertIn(site, errors.getvalue())
        self.assertIn("development.url", errors.getvalue())

    def test_a_single_site_opens_without_a_connection(self):
        with mock.patch.object(socket, "create_connection") as connect:
            for value, flags, expected in (
                (ALLOWED, [], ALLOWED),
                ([ALLOWED], [], ALLOWED),
                (ALLOWED, [""], ALLOWED),
                ([ALLOWED, LOCAL], [LOCAL + "/x"], LOCAL + "/x"),
            ):
                with self.subTest(value=value, flags=flags):
                    self.assertEqual(self.choose_site({"browser": {"url": value}}, *flags), (expected, ""))
        connect.assert_not_called()

    def test_invalid_site_lists_stop_before_any_connection(self):
        with mock.patch.object(socket, "create_connection") as connect:
            for section, value, message in (
                ("browser", [], "pass a URL or set browser.url"),
                ("browser", [ALLOWED, None], "browser.url must be a URL or a list of URLs"),
                ("browser", [ALLOWED, [LOCAL]], "browser.url must be a URL or a list of URLs"),
                ("browser", [ALLOWED, "http://example.org"], "browser.url: use HTTPS"),
                ("development", [ALLOWED, "https://user:pw@example.com"], "development.url: use a URL without"),
            ):
                config = {"browser": {"url": [ALLOWED, LOCAL]}, section: {"url": value}}
                with self.subTest(value=value), self.assertRaisesRegex(uispec.SpecError, message) as error:
                    self.choose_site(config)
                self.assertNotIn("pw", str(error.exception))
        connect.assert_not_called()

    def test_browser_search_takes_the_newest_build_and_never_looks_inside_the_application(self):
        def install(build):
            binary = Path(build, "chrome-linux/chrome")
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            return str(binary.resolve())

        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.object(shutil, "which", return_value=None),
        ):
            install("cache/chromium-999")
            newest = install("cache/chromium-1260")
            with mock.patch.dict(os.environ, PLAYWRIGHT_BROWSERS_PATH="cache"):
                self.assertEqual(uispec.browser_executable(None), newest)
            install("chromium-1")
            install("ms-playwright/chromium-1")
            empty = dict.fromkeys(("PLAYWRIGHT_BROWSERS_PATH", "XDG_CACHE_HOME", "LOCALAPPDATA"), "")
            home = str(Path(tmp, "home"))
            with (
                mock.patch.dict(os.environ, {**empty, "HOME": home, "USERPROFILE": home}),
                self.assertRaisesRegex(uispec.SpecError, "install Chromium"),
            ):
                uispec.browser_executable(None)

    def test_open_rejects_missing_browser_without_starting_a_server(self):
        with contextlib.redirect_stderr(io.StringIO()) as errors, mock.patch.object(uispec, "make_server") as server:
            self.assertEqual(uispec.main(["open", ALLOWED, "--browser", "missing-ui-spec-browser"]), 1)
        self.assertIn("--browser", errors.getvalue())
        server.assert_not_called()

    def open_until(self, action):
        """Run open with an action in place of the browser and return the folder of its profile."""
        folders = []

        def browser(command, _server):
            profile = next(item for item in command if item.startswith("--user-data-dir="))
            folders.append(Path(profile.partition("=")[2]).parent)
            self.assertTrue(folders[0].is_dir())
            action()
            return 0

        with (
            tempfile.TemporaryDirectory() as specs,
            contextlib.redirect_stdout(io.StringIO()),
            mock.patch.object(uispec, "launch_browser", side_effect=browser),
        ):
            self.assertEqual(uispec.main(["open", ALLOWED, "--browser", sys.executable, "--dir", specs]), 0)
        return folders[0]

    def test_each_stop_signal_removes_the_profile_once(self):
        restore_signals(self)
        for stop in uispec.STOP_SIGNALS:
            with self.subTest(stop.name):
                signal.signal(stop, signal.SIG_DFL)
                self.assertFalse(self.open_until(lambda stop=stop: signal.raise_signal(stop)).exists())
                # The launcher, a supervisor or the shell can repeat the signal while the browser closes.
                for repeated in uispec.STOP_SIGNALS:
                    signal.raise_signal(repeated)

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "the system has no terminal hangup")
    def test_nohup_keeps_the_browser_after_the_terminal_closes(self):
        restore_signals(self)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.open_until(lambda: signal.raise_signal(signal.SIGHUP))
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)

    def test_private_server_requires_session_key_and_removes_profile(self):
        settings = {"sites": {"browser": [ALLOWED], "development": [LOCAL]}, "panel": "open", "exclude": []}
        with tempfile.TemporaryDirectory() as tmp, uispec.browser_session(tmp, settings) as (folder, server):
            self.assertNotIn(server.browser_key, (folder / "inspector.js").read_text())
            self.assertIn(server.browser_key, (folder / "worker.js").read_text())
            manifest = json.loads((folder / "manifest.json").read_text())
            self.assertEqual(manifest["host_permissions"], ["http://127.0.0.1/*"])
            self.assertEqual(manifest["content_scripts"][0]["matches"], [ALLOWED + "/*", "http://localhost/*"])
            for method in ("GET", "POST", "OPTIONS"):
                with contextlib.closing(http.client.HTTPConnection(*server.server_address)) as conn:
                    conn.request(method, CART, headers={"Origin": LOCAL})
                    self.assertEqual(conn.getresponse().status, 403)
            with contextlib.closing(http.client.HTTPConnection(*server.server_address)) as conn:
                conn.request("GET", CART, headers={"X-UI-Spec-Session": server.browser_key})
                self.assertEqual(conn.getresponse().status, 200)
        self.assertFalse(folder.parent.exists())


class ApplicationRoot(unittest.TestCase):
    def test_root_selects_the_application_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            Path("app/ui-spec").mkdir(parents=True)
            Path("app/ui-spec/cart.yaml").write_text(encode(sample()))
            Path("elsewhere").mkdir()
            for command in (["check", "--pending"], ["prompt", "--page", "/cart"], ["clean", "--chat", "--dry-run"]):
                with (
                    self.subTest(command=command),
                    contextlib.chdir("elsewhere"),
                    contextlib.redirect_stdout(io.StringIO()) as out,
                ):
                    self.assertEqual(uispec.main([*command, "--root", "../app"]), 0)
                    # Paths stay relative to the application, where the assistant applies the tasks.
                    self.assertIn("ui-spec/cart.yaml", out.getvalue())
                    self.assertNotIn("app/ui-spec", out.getvalue())

    def test_root_supplies_the_browser_configuration(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.object(uispec, "make_server") as server,
        ):
            Path("app").mkdir()
            Path("app/ui-spec.config.yaml").write_text(f"version: 1\nbrowser:\n  url: {ALLOWED}\n")
            for options, error in (([], "pass a URL"), (["--root", "app"], "--browser")):
                with (
                    self.subTest(options=options),
                    contextlib.chdir(tmp),
                    contextlib.redirect_stderr(io.StringIO()) as errors,
                ):
                    self.assertEqual(uispec.main(["open", *options, "--browser", "missing-ui-spec-browser"]), 1)
                self.assertIn(error, errors.getvalue())
        server.assert_not_called()

    def test_a_missing_root_is_a_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("argument --root", usage_error(self, "check", "--root", str(Path(tmp) / "missing")))

    def test_a_dir_that_is_not_a_directory_stops_before_any_server(self):
        # Like ./ui-spec in the folder that holds the launcher installed under that name.
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.chdir(tmp),
            mock.patch.object(uispec, "make_server") as server,
        ):
            Path("ui-spec").write_text("")
            for command in (["open", ALLOWED], ["serve"]):
                with self.subTest(command=command):
                    self.assertIn("ui-spec is not a directory", usage_error(self, *command))
        server.assert_not_called()


class Serve(unittest.TestCase):
    def serve(self, *options):
        errors = io.StringIO()
        quiet = contextlib.redirect_stdout(io.StringIO())
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stderr(errors), quiet:
            return uispec.main(["serve", "--dir", folder, *options]), errors.getvalue()

    @mock.patch.object(uispec, "serve")
    def test_invalid_origins_fail_before_starting_the_server(self, serve):
        for origin in ("https://shop.example:70000", "https://[invalid", "https://user@shop.example:443"):
            with self.subTest(origin=origin):
                self.assertIn("argument --origin", usage_error(self, "serve", "--origin", origin))
        serve.assert_not_called()

    def test_reports_a_port_outside_the_valid_range(self):
        code, errors = self.serve("--port", "70000")
        self.assertEqual(code, 1)
        self.assertIn(f"cannot listen on {uispec.HOST}:70000", errors)

    def test_each_stop_signal_ignores_the_copy_forwarded_by_the_launcher(self):
        restore_signals(self)
        for stop in uispec.STOP_SIGNALS:

            def interrupt(stop=stop):
                signal.raise_signal(stop)
                self.fail("the server goes on")

            with (
                self.subTest(stop.name),
                mock.patch.object(http.server.ThreadingHTTPServer, "serve_forever", side_effect=interrupt),
            ):
                signal.signal(stop, signal.SIG_DFL)
                self.assertEqual(self.serve("--port", "0"), (0, ""))
                signal.raise_signal(stop)


if __name__ == "__main__":
    unittest.main()
