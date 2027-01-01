#!/usr/bin/env python3
"""Local UI Spec v1 server and validator for project and page files."""

from __future__ import annotations

import argparse
import hashlib
import html
import http.server
import io
import json
import os
import re
import secrets
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, suppress
from http import HTTPStatus
from pathlib import Path
from types import FrameType
from typing import Any, NoReturn, TypedDict, cast
from urllib.parse import SplitResult, parse_qs, unquote, urlsplit

try:
    import yaml
except ModuleNotFoundError as error:
    if error.name != "yaml":
        raise
    sys.exit("UI Spec requires PyYAML. In your Python environment run: python -m pip install PyYAML")

PACKAGE_VERSION = "1.1.0"
VERSION = 1
PROJECT = "@global"
MISSING = "missing"
EXTENSION = ".yaml"
# Leave room for the extension even when the route contains multibyte characters.
PAGE_LIMIT = 200
# Keep the same size limit for requests, existing files and encoded YAML.
BODY_LIMIT = 1 << 20
# Read this much of a request that is too large, so that its sender can finish and see why it failed.
DISCARD_LIMIT = 16 * BODY_LIMIT
# Repeated aliases can expand a small YAML file into many nodes.
NODE_LIMIT = 100_000
NODE_LIMIT_ERROR = "the file has too many YAML nodes"
# The browser validates breakpoints with Number.isSafeInteger.
MAX_WIDTH = 2**53 - 1
# Object.entries sorts array indices before other keys. The upper bound is exclusive.
JS_ARRAY_INDEX_LIMIT = 2**32 - 1
# Deeply nested input can exhaust the interpreter stack before any limit applies.
INVALID = (ValueError, RecursionError)
# Closing the terminal sends SIGHUP, which Windows lacks.
STOP_SIGNALS = tuple(item for item in signal.Signals if item.name in ("SIGHUP", "SIGINT", "SIGTERM"))
DEFAULT_PORT = 4790
DEFAULT_DIR = "ui-spec"
CONFIG_FILE = "ui-spec.config.yaml"
PANEL_CHOICES = ("open", "collapsed")
HOST = "127.0.0.1"
LOCALHOST = "localhost"
DEFAULT_WEB_PORTS = {"http": 80, "https": 443}
CONNECT_SECONDS = 3
OVERLAY = Path(__file__).resolve().with_name("ui-spec-overlay.js")
OVERLAY_PATH = "/" + OVERLAY.name
SPEC_PATH = "/ui-spec"
STATIC_METHODS = "GET, OPTIONS"
SPEC_METHODS = "GET, POST, OPTIONS"
JSON_TYPE = "application/json"
UTF8 = "; charset=utf-8"
INVALID_PAGE = f"page must be a path such as /cart without control characters, up to {PAGE_LIMIT} UTF-8 bytes"
HEADER = (
    "# UI Spec: edited with the UI Spec overlay or by hand.\n"
    "# rules = permanent instructions · chat and before = pending requests\n"
)


class Breakpoints(TypedDict):
    tablet: int
    desktop: int


class Before(TypedDict, total=False):
    description: str | None
    breakpoints: Breakpoints | None
    devices: dict[str, str | None]


# NotRequired would mark the optional fields in one class, but it needs Python 3.11.
class _Selector(TypedDict):
    selector: str


class Element(_Selector, total=False):
    view: str
    label: str
    description: str
    breakpoints: Breakpoints
    devices: dict[str, str]
    rules: list[str]
    before: Before
    chat: list[str]


class _Page(TypedDict):
    version: int
    page: str
    elements: dict[str, Element]


class Spec(_Page, total=False):
    """A document as normalize returns it."""

    breakpoints: Breakpoints


TOP_KEYS = ("version", "page", "breakpoints", "elements")
DEFAULT_BREAKPOINTS: Breakpoints = {"tablet": 768, "desktop": 1024}
BREAKPOINT_KEYS = tuple(DEFAULT_BREAKPOINTS)
# Mobile covers all widths below tablet.
DEVICE_KEYS = ("mobile", *BREAKPOINT_KEYS, "touch", "print")
TEXT_FIELDS = ("view", "label", "description")
LIST_FIELDS = ("rules", "chat")
# An element keeps this field order in the file.
ELEMENT_KEYS = ("selector", *TEXT_FIELDS, "breakpoints", "devices", "rules", "before", "chat")
CHANGE_FIELDS = ("description", "breakpoints", *(f"devices.{key}" for key in DEVICE_KEYS))
BEFORE_KEYS = ("description", "breakpoints", "devices")

NULLS = {"", "~", "null", "Null", "NULL"}
INT_RE = re.compile(r"[-+]?[0-9]+")
NAME_UNSAFE = re.compile(r"[^a-zA-Z0-9_-]+")
# Half of a surrogate pair cannot travel as UTF-8: the file would be written, but no reply could return it.
SURROGATE = re.compile(r"[\ud800-\udfff]")
# Escaped punctuation and leading digits belong to the ID, even when CSS.escape adds a space.
CSS_ESCAPE = re.compile(r"\\(?:[0-9a-fA-F]{1,6} ?|[^\n\r\f])")
STABLE_SELECTOR = re.compile(r"#[\w\u0080-\U0010ffff-]+|\[data-ui-id=[^\]]+\]")


# What JavaScript trims, so that both sides find the same text empty. Python also strips U+001C to U+001F and
# U+0085, and leaves U+FEFF.
JS_SPACE = "".join(
    map(chr, (*range(9, 14), 32, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF))
)


class SpecError(ValueError):
    """The document violates the UI Spec format."""


class Plain(str):
    """Only an unquoted scalar can represent a number in the document."""

    __slots__ = ()


# ---------- format ----------


def file_name(page: str) -> str:
    """Map each route to a single file name without path separators."""
    name = PROJECT if page == PROJECT else NAME_UNSAFE.sub("_", page.strip("/")) or "index"
    return name + EXTENSION


def too_large(what: str) -> str:
    return f"{what} is larger than {BODY_LIMIT >> 20} MiB"


def valid_page(page: str) -> bool:
    # Half of a surrogate pair cannot be encoded, so rule it out before measuring.
    return page == PROJECT or (
        page.startswith("/")
        and not any(unicodedata.category(char) in ("Cc", "Cs") for char in page)
        and len(page.encode()) <= PAGE_LIMIT
    )


def from_yaml(text: str) -> Any:
    """Read scalar text directly to avoid YAML 1.1 coercions such as no, on and 10:30."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    # PyYAML hands the number of an escape to chr, which overflows with some of those beyond Unicode.
    except (yaml.YAMLError, OverflowError, *INVALID) as err:
        raise SpecError(f"invalid YAML: {err}") from None
    if root is None:
        raise SpecError("the file is empty")
    budget = [NODE_LIMIT]
    try:
        return _from_node(root, budget)
    except RecursionError:
        raise SpecError("recursive or excessively nested YAML") from None


def _unique_mapping(pairs: Iterable[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise SpecError(f"key {key!r} is repeated")
        out[key] = value
    return out


def _from_node(node: yaml.Node, budget: list[int]) -> Any:
    budget[0] -= 1
    if budget[0] < 0:
        raise SpecError(NODE_LIMIT_ERROR)
    if isinstance(node, yaml.MappingNode):
        if any(not isinstance(key, yaml.ScalarNode) for key, _ in node.value):
            raise SpecError("every key must be text")
        return _unique_mapping((key.value, _from_node(value, budget)) for key, value in node.value)
    if isinstance(node, yaml.SequenceNode):
        return [_from_node(item, budget) for item in node.value]
    # A composed node that is neither a mapping nor a sequence is a scalar.
    scalar = cast(yaml.ScalarNode, node)
    if scalar.style is None:
        return None if scalar.value in NULLS else Plain(scalar.value)
    return scalar.value


def _mapping(value: object, where: str, allowed: Collection[str] | None) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SpecError(f"{where} must be a mapping")
    for key in value:
        if not isinstance(key, str) or SURROGATE.search(key):
            raise SpecError(f"{where} has a key that is not valid text")
        if allowed is not None and key not in allowed:
            raise SpecError(f"unknown field {key!r} in {where}")
    return value


def _integer(value: object, where: str) -> int:
    if value is None:
        return 0
    # JSON true and false are integers in Python.
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, Plain) and INT_RE.fullmatch(value):
        return int(value)
    raise SpecError(f"{where} must be a whole number")


def _text(value: object, where: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        if SURROGATE.search(value):
            raise SpecError(f"{where} must be valid Unicode text")
        return str(value)
    raise SpecError(f"{where} must be text")


def _text_fields(raw: Mapping[str, object], names: Iterable[str], where: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for name in names:
        value = _text(raw.get(name), f"{where}.{name}")
        if value:
            fields[name] = value
    return fields


def _breakpoints(value: object, where: str) -> dict[str, Breakpoints]:
    if value is None:
        return {}
    raw = _mapping(value, where, BREAKPOINT_KEYS)
    limits = {name: _integer(raw.get(name), f"{where}.{name}") for name in BREAKPOINT_KEYS}
    if not 0 < limits["tablet"] < limits["desktop"]:
        raise SpecError(f"{where} must satisfy 0 < tablet < desktop")
    if limits["desktop"] > MAX_WIDTH:
        raise SpecError(f"{where} must use integers up to {MAX_WIDTH}")
    return {"breakpoints": cast(Breakpoints, limits)}


def _devices(value: object, where: str) -> dict[str, str]:
    return _text_fields(_mapping(value, where, DEVICE_KEYS), DEVICE_KEYS, where)


def _text_lists(raw: Mapping[str, object], names: Iterable[str], where: str) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    for name in names:
        items = raw.get(name)
        if items is None:
            continue
        if not isinstance(items, list) or None in items:
            raise SpecError(f"{where}.{name} must be a list of strings")
        if items:
            fields[name] = [_text(item, f"{where}.{name}") for item in items]
    return fields


def _old_text(value: object, where: str) -> str | None:
    if value is None:
        return None
    text = _text(value, where)
    if not text:
        raise SpecError(f"{where} must be nonempty text or null")
    return text


def _before(value: object, key: str) -> Before:
    path = f"{key}.before"
    raw = _mapping(value, path, BEFORE_KEYS)
    if not raw:
        raise SpecError(f"{path} must contain at least one field")
    result: Before = {}
    if "description" in raw:
        result["description"] = _old_text(raw["description"], f"{path}.description")
    if "breakpoints" in raw:
        result["breakpoints"] = _breakpoints(raw["breakpoints"], f"{path}.breakpoints").get("breakpoints")
    if "devices" in raw:
        devices = _mapping(raw["devices"], f"{path}.devices", DEVICE_KEYS)
        if not devices:
            raise SpecError(f"{path}.devices must contain at least one device")
        result["devices"] = {d: _old_text(devices[d], f"{path}.devices.{d}") for d in DEVICE_KEYS if d in devices}
    return result


def _element(key: str, data: object) -> Element:
    raw = _mapping(data, f"element {key!r}", ELEMENT_KEYS)
    selector = _text(raw.get("selector"), f"{key}.selector")
    if not all(text.strip(JS_SPACE) for text in (key, selector)):
        raise SpecError("every element needs a key and a selector")
    fields = {
        "selector": selector,
        **_text_fields(raw, TEXT_FIELDS, key),
        **_breakpoints(raw.get("breakpoints"), f"{key}.breakpoints"),
        "devices": _devices(raw.get("devices"), f"{key}.devices"),
        **_text_lists(raw, LIST_FIELDS, key),
        "before": _before(raw["before"], key) if "before" in raw else {},
    }
    return cast(Element, {name: fields[name] for name in ELEMENT_KEYS if fields.get(name)})


def _natural(key: str) -> list[int | str]:
    # Natural order keeps numbered keys such as item2 and item10 in sequence. The split leaves the digit runs
    # at odd positions; str.isdigit would also accept characters that int() rejects, such as "²".
    return [int(part) if index % 2 else part for index, part in enumerate(re.split(r"(\d+)", key))]


def normalize(data: object) -> Spec:
    """Validate a document and return its fields in canonical file order."""
    spec = _mapping(data, "the spec", TOP_KEYS)
    if _integer(spec.get("version"), "version") != VERSION:
        raise SpecError(f"version must be {VERSION}")
    page = _text(spec.get("page"), "page")
    if not valid_page(page):
        raise SpecError(INVALID_PAGE)
    limits = _breakpoints(spec.get("breakpoints"), "breakpoints")

    raw_elements = _mapping(spec.get("elements"), "elements", None)
    elements = {key: _element(key, raw_elements[key]) for key in sorted(raw_elements, key=_natural)}
    return cast(Spec, {"version": VERSION, "page": page, **limits, "elements": elements})


def parse_yaml(text: str) -> Spec:
    return normalize(from_yaml(text))


class SpecDumper(yaml.SafeDumper):
    # PyYAML passes indentless by name, so the override has to keep the argument that it discards.
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:  # noqa: ARG002
        # Indent list entries under their field in the exported YAML.
        return super().increase_indent(flow, False)

    def represent_str(self, data: str) -> yaml.ScalarNode:
        # Outside double quotes PyYAML writes these as line breaks. U+0085 reads back as a space, and YAML 1.2
        # readers keep the indentation after the other two or reject the file.
        style = '"' if re.search("[\x85\u2028\u2029]", data) else None
        return self.represent_scalar("tag:yaml.org,2002:str", data, style=style)


SpecDumper.add_representer(str, SpecDumper.represent_str)


def _node_count(value: object) -> int:
    # Match _from_node: count each container and scalar value, excluding mapping keys.
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return 1
    return 1 + sum(_node_count(item) for item in value)


def to_yaml(spec: Spec) -> str:
    if _node_count(spec) > NODE_LIMIT:
        raise SpecError(NODE_LIMIT_ERROR)
    body = yaml.dump(
        spec, Dumper=SpecDumper, sort_keys=False, allow_unicode=True, width=108, default_flow_style=False, indent=2
    )
    return HEADER + body


def positional(selector: str) -> bool:
    """Structural selectors can point to different elements after a reorder."""
    return not STABLE_SELECTOR.fullmatch(CSS_ESCAPE.sub("_", selector.strip(JS_SPACE)))


# ---------- server ----------


def site_origin(scheme: str, host: str, port: int | None) -> str:
    """Write an origin as browsers do: IPv6 in brackets and no default port."""
    authority = f"[{host}]" if ":" in host else host
    return f"{scheme}://{authority}" + ("" if port in (None, DEFAULT_WEB_PORTS[scheme]) else f":{port}")


def normalize_origin(value: str) -> str:
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as err:
        raise argparse.ArgumentTypeError("invalid origin or port") from err
    if parts.scheme not in DEFAULT_WEB_PORTS or not parts.hostname or parts.username is not None:
        raise argparse.ArgumentTypeError("expected an origin such as https://shop.example")
    return site_origin(parts.scheme, parts.hostname, port)


def is_loopback(host: str) -> bool:
    """Browsers resolve these names to this computer without asking a DNS server."""
    return host in (HOST, LOCALHOST, "::1") or host.endswith(".localhost")


def allowed_origin(origin: str, extra: Collection[str]) -> bool:
    if origin in extra:
        return True
    try:
        parts = urlsplit(origin)
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme not in DEFAULT_WEB_PORTS:
        return False
    return is_loopback(host) or host.endswith(".test")


def bookmarklet(base: str) -> str:
    return (
        "javascript:(()=>{if(window.UISpec){UISpec.open();return}"
        "const s=document.createElement('script');"
        f"s.src='{base}{OVERLAY_PATH}';s.dataset.endpoint='{base}{SPEC_PATH}';"
        "s.onload=()=>window.UISpec&&UISpec.open();document.head.appendChild(s)})()"
    )


def script_tag(base: str) -> str:
    return f'<script src="{base}{OVERLAY_PATH}" data-endpoint="{base}{SPEC_PATH}" defer></script>'


def index_page(base: str, spec_dir: Path) -> str:
    mark = html.escape(bookmarklet(base), quote=True)
    tag = html.escape(script_tag(base))
    folder = html.escape(str(spec_dir))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>UI Spec</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:46rem;margin:2rem auto;padding:0 1rem}}
code,pre{{background:#f3f4f6;padding:.1rem .3rem;border-radius:4px}}pre{{padding:.75rem;overflow:auto}}
a.mark{{display:inline-block;padding:.4rem .8rem;background:#111;color:#fff;border-radius:6px;text-decoration:none}}
</style></head><body>
<h1>UI Spec</h1>
<p>Saving specifications in <code>{folder}</code>.</p>
<h2>Bookmarklet</h2>
<p>Drag this button to your bookmarks bar. Click it on the page you want to annotate.
<a class="mark" href="{mark}">UI Spec</a></p>
<h2>Development script</h2>
<p>Include this tag only in development builds.</p>
<pre>{tag}</pre>
<p>Open the panel with Alt+Shift+S. Choose Page or Project, select an element and press Save.</p>
</body></html>
"""


def refuse_link(path: Path) -> None:
    # The replacement would leave the target of the link with the old content.
    if path.is_symlink():
        raise SpecError("refusing to replace a symbolic link")


@contextmanager
def staged_write(path: Path, data: bytes) -> Iterator[Path]:
    """Keep the replacement on the same filesystem and hold the shared writer lock."""
    refuse_link(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        # The server and clean run in separate processes. Serialize their final revision check and rename.
        lock = path.with_suffix(EXTENSION + ".lock")
        try:
            lock.touch(exist_ok=False)
        except FileExistsError:
            raise ConflictError(f"another writer holds {lock.name}") from None
        try:
            yield Path(temporary)
        finally:
            lock.unlink()
    finally:
        Path(temporary).unlink(missing_ok=True)


def require_revision(path: Path, page: str, expected: str) -> None:
    _, revision = read_document(path, page)
    if revision != expected:
        raise ConflictError("file changed, read it again before writing")


def write_atomic(path: Path, page: str, temporary: Path, expected: str) -> None:
    # External editors may ignore the lock, so recheck even after a batch preflight.
    require_revision(path, page, expected)
    temporary.replace(path)


class ConflictError(SpecError):
    """A file belongs to another route or changed since it was read."""


def display_name(path: Path) -> str:
    # Relative paths are usable from the caller's checkout. Keep private absolute prefixes out of prompts and HTTP.
    return (Path(path.parent.name) / path.name if path.is_absolute() else path).as_posix()


def problem(err: Exception) -> str:
    # The text of a system error repeats the absolute path that display_name leaves out.
    return (isinstance(err, OSError) and err.strerror) or str(err)


def revision_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_limited(path: Path, what: str) -> bytes:
    with path.open("rb") as file:
        data = file.read(BODY_LIMIT + 1)
    if len(data) > BODY_LIMIT:
        raise SpecError(too_large(what))
    return data


def read_file(path: Path) -> tuple[Spec, bytes]:
    data = read_limited(path, "the file")
    return parse_yaml(data.decode("utf-8")), data


def read_document(path: Path, page: str) -> tuple[Spec | None, str]:
    try:
        spec, data = read_file(path)
    except FileNotFoundError:
        return None, MISSING
    if spec["page"] != page:
        raise ConflictError(f"file belongs to {spec['page']}, requested {page}")
    return spec, revision_of(data)


class Server(http.server.ThreadingHTTPServer):
    # http.server types the server of a handler as a plain BaseServer, which has none of these.
    display_dir: Path
    spec_dir: Path
    origins: frozenset[str]
    browser_key: str | None
    browser_ready: threading.Event
    base: str

    def __init__(self, port: int) -> None:
        self.saving = threading.Lock()
        super().__init__((HOST, port), Handler)

    def server_bind(self) -> None:
        # HTTPServer also looks up the name of the address. Nothing here uses it, and macOS can take 30 seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name = HOST
        self.server_port = self.server_address[1]

    def server_close(self) -> None:
        super().server_close()
        # The threads of the requests end with the process. Let the current save finish and answer, or the lock file
        # it leaves would refuse every later one. This lock is never released, so a save that still waits is dropped.
        self.saving.acquire()


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "ui-spec"
    server: Server
    cors = None

    def route(self) -> None:
        # A DNS rebinding request still carries the external site name in Host. Browsers omit the default port.
        name, _, port = (self.headers.get("Host") or "").lower().partition(":")
        port = port or str(DEFAULT_WEB_PORTS["http"])
        if name not in (HOST, LOCALHOST) or port != str(self.server.server_address[1]):
            return self.fail(HTTPStatus.FORBIDDEN, f"use {self.server.base}")
        try:
            url = urlsplit(self.path)
        except ValueError as err:
            return self.fail(HTTPStatus.BAD_REQUEST, str(err))
        if self.server.browser_key:
            return self.browser_request(url, self.server.browser_key)
        origin = self.headers.get("Origin")
        if origin is not None:
            if not allowed_origin(origin, self.server.origins):
                message = f"origin {origin} is not allowed: restart with --origin {origin}"
                return self.fail(HTTPStatus.FORBIDDEN, message)
            self.cors = origin
        if self.command == "OPTIONS":
            return self.preflight()
        if url.path == SPEC_PATH:
            return self.spec(url)
        return self.static(url)

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # Browser mode follows real navigation. Keep visited routes out of the terminal.
        if not self.server.browser_key:
            super().log_request(code, size)

    def browser_request(self, url: SplitResult, expected: str) -> None:
        # Even localhost pages accepted by serve must not access the private browser session.
        key = self.headers.get("X-UI-Spec-Session", "")
        if not key.isascii() or not secrets.compare_digest(key, expected):
            return self.fail(HTTPStatus.FORBIDDEN, "browser session required")
        if self.command == "GET" and url.path == SPEC_PATH + "/ready":
            self.server.browser_ready.set()
            return self.send(HTTPStatus.NO_CONTENT, JSON_TYPE, b"")
        if url.path == SPEC_PATH:
            return self.spec(url)
        return self.fail(HTTPStatus.NOT_FOUND, "not found")

    def static(self, url: SplitResult) -> None:
        if url.path not in ("/", OVERLAY_PATH):
            return self.fail(HTTPStatus.NOT_FOUND, "not found")
        if self.command != "GET":
            return self.fail(HTTPStatus.METHOD_NOT_ALLOWED, "use GET", allow=STATIC_METHODS)
        if url.path == "/":
            body = index_page(self.server.base, self.server.spec_dir).encode()
            return self.send(HTTPStatus.OK, "text/html" + UTF8, body)
        return self.send(HTTPStatus.OK, "text/javascript" + UTF8, OVERLAY.read_bytes())

    do_GET = do_HEAD = do_POST = do_OPTIONS = do_PUT = do_DELETE = do_PATCH = route

    def preflight(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        if self.cors:
            self.send_header("Access-Control-Allow-Methods", SPEC_METHODS)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Max-Age", "600")
            if self.headers.get("Access-Control-Request-Private-Network") == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
        self.common_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def spec(self, url: SplitResult) -> None:
        query = parse_qs(url.query)
        page = query.get("page", [""])[0]
        if not valid_page(page):
            return self.fail(HTTPStatus.BAD_REQUEST, INVALID_PAGE)
        path = self.server.spec_dir / file_name(page)
        display = display_name(self.server.display_dir / path.name)
        try:
            if self.command == "GET":
                return self.reply_document(display, *read_document(path, page))
            if self.command == "POST":
                return self.save(page, path, display, query.get("revision", [MISSING])[0])
            return self.fail(HTTPStatus.METHOD_NOT_ALLOWED, "use GET or POST", allow=SPEC_METHODS)
        except ConflictError as err:
            return self.fail(HTTPStatus.CONFLICT, f"{display}: {err}")
        except INVALID as err:
            return self.fail(HTTPStatus.UNPROCESSABLE_ENTITY, f"{display}: {err}")
        except OSError as err:
            return self.fail(HTTPStatus.INTERNAL_SERVER_ERROR, f"{display}: {problem(err)}")

    def save(self, page: str, path: Path, display: str, expected: str) -> None:
        # Requiring JSON prevents cross-origin form posts from bypassing preflight.
        if self.headers.get_content_type() != JSON_TYPE:
            return self.fail(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"send the spec as {JSON_TYPE}")
        length = self.headers.get("Content-Length")
        # str.isdigit alone also accepts characters that int() rejects, such as "²".
        if length is None or not (length.isascii() and length.isdigit()):
            return self.fail(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required")
        size = int(length)
        if size > BODY_LIMIT:
            self.fail(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, too_large("the spec"))
            return self.discard(size)
        raw = self.rfile.read(size)
        try:
            spec = normalize(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_mapping))
            if spec["page"] != page:
                raise SpecError("the spec describes another page")
            data = to_yaml(spec).encode("utf-8")
        except INVALID as err:
            return self.fail(HTTPStatus.BAD_REQUEST, str(err))
        if len(data) > BODY_LIMIT:
            return self.fail(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, too_large("the resulting YAML"))
        with self.server.saving:
            with staged_write(path, data) as temporary:
                write_atomic(path, page, temporary, expected)
            return self.reply_document(display, spec, revision_of(data))

    def discard(self, size: int) -> None:
        # Closing a connection with unread data resets it while the client is still sending.
        left = min(size, DISCARD_LIMIT)
        # The client may also leave as soon as it reads the answer.
        with suppress(ConnectionError):
            while left and (data := self.rfile.read(min(left, BODY_LIMIT))):
                left -= len(data)

    def reply_document(self, display: str, spec: Spec | None, revision: str) -> None:
        return self.reply(HTTPStatus.OK, {"spec": spec, "file": display, "revision": revision})

    def common_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.cors:
            self.send_header("Access-Control-Allow-Origin", self.cors)
            self.send_header("Vary", "Origin")

    def send(self, status: HTTPStatus, content_type: str, body: bytes, allow: str | None = None) -> None:
        self.send_response(status)
        if allow:
            self.send_header("Allow", allow)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.common_headers()
        self.end_headers()
        # Every route refuses HEAD, and those errors also have to leave out the body that Content-Length announces.
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply(self, status: HTTPStatus, payload: Mapping[str, object], allow: str | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send(status, JSON_TYPE + UTF8, body, allow)

    def fail(self, status: HTTPStatus, message: str, allow: str | None = None) -> None:
        self.reply(status, {"error": message}, allow)


def make_server(spec_dir: str | Path, port: int = DEFAULT_PORT, origins: Iterable[str] = ()) -> Server:
    server = Server(port)
    server.display_dir = Path(spec_dir)
    server.spec_dir = server.display_dir.resolve()
    server.origins = frozenset(origins)
    server.browser_key = None
    server.base = f"http://{HOST}:{server.server_address[1]}"
    return server


def _interrupt(_signum: int, _frame: FrameType | None) -> NoReturn:
    # A terminal interrupts the whole process group, and the launcher then forwards the signal once more. Only
    # the first one may stop the command: a repeat would otherwise strike at any point of the shutdown.
    for repeated in STOP_SIGNALS:
        signal.signal(repeated, signal.SIG_IGN)
    raise KeyboardInterrupt


def catch_stop_signals() -> None:
    for stop in STOP_SIGNALS:
        # nohup ignores SIGHUP beforehand so that the command outlives the terminal.
        if stop.name != "SIGHUP" or signal.getsignal(stop) != signal.SIG_IGN:
            signal.signal(stop, _interrupt)


def serve(args: argparse.Namespace) -> int:
    if not OVERLAY.is_file():
        print(f"missing {OVERLAY}", file=sys.stderr)
        return 1
    try:
        server = make_server(args.dir, args.port, args.origin)
    # A port outside 0-65535 overflows before the system can refuse it.
    except (OSError, OverflowError) as err:
        print(f"cannot listen on {HOST}:{args.port}: {err}", file=sys.stderr)
        return 1
    print(f"UI Spec: {server.base}/ → {server.spec_dir}", flush=True)
    print(f"Development tag: {script_tag(server.base)}", flush=True)
    catch_stop_signals()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# ---------- isolated browser ----------


def browser_target(value: str) -> tuple[str, str]:
    # A YAML escape can leave a surrogate that the operating system cannot pass to Chromium.
    _text(value, "URL")
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        port = parts.port
    except ValueError as err:
        raise SpecError("invalid browser URL") from err
    if (
        not host
        or parts.username is not None
        or not re.fullmatch(r"[a-z0-9._-]+|::1", host)
        or port == 0
        or "\\" in value
        or any(ord(char) <= 32 for char in value)
    ):
        raise SpecError("use a URL without credentials, spaces or wildcards")
    if parts.scheme != "https" and not (parts.scheme == "http" and is_loopback(host)):
        raise SpecError("use HTTPS or a local HTTP URL such as http://localhost:8080")
    return site_origin(parts.scheme, host, port), site_origin(parts.scheme, host, None) + "/*"


def configured_sites(section: Mapping[str, Any], name: str) -> list[str]:
    value = section.get("url")
    urls = value if isinstance(value, list) else [] if value is None else [value]
    for url in urls:
        if not isinstance(url, str):
            raise SpecError(f"{name}.url must be a URL or a list of URLs")
        try:
            browser_target(url)
        except SpecError as err:
            raise SpecError(f"{name}.url: {err}") from None
    return urls


def connection_error(url: str) -> str | None:
    """Say why a site does not accept connections, without sending it a request."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    # Browsers find the subdomains of localhost by themselves. The system may not.
    if host.endswith(".localhost"):
        host = LOCALHOST
    try:
        with socket.create_connection((host, parts.port or DEFAULT_WEB_PORTS[parts.scheme]), CONNECT_SECONDS):
            return None
    # A label that is too long for a host name fails before any search for its address.
    except (OSError, UnicodeError) as err:
        return problem(err)


def first_available(urls: Sequence[str], source: str) -> str:
    # The browser explains by itself why the only site fails.
    if len(urls) == 1:
        return urls[0]
    for url in urls:
        error = connection_error(url)
        if error is None:
            return url
        print(f"{browser_target(url)[0]}: {error}", file=sys.stderr, flush=True)
    raise SpecError(f"no site in {source} accepts connections")


def path_prefixes(paths: Iterable[str]) -> list[str]:
    # The bridge compares decoded paths, and one copied from the address bar comes encoded.
    prefixes = [unquote(_text(path, "excluded path")).rstrip("/") for path in paths]
    if any(not prefix.startswith("/") or "?" in prefix or "#" in prefix for prefix in prefixes):
        raise SpecError("exclude a path such as /account/auth")
    return prefixes


class LaunchSettings(TypedDict):
    browser: list[str]
    development: list[str]
    exclude: list[str]
    panel: str


def read_config(replaced: Collection[str] = ()) -> LaunchSettings:
    """Validate the launch settings of the application, except the replaced fields. An absent file sets nothing."""
    # Keep launch settings outside ui-spec/ so /config remains a valid page.
    path = Path(CONFIG_FILE)
    config: dict[str, Any] = {}
    if path.is_file():
        data = read_limited(path, str(path))
        config = _mapping(from_yaml(data.decode()), str(path), ("version", "browser", "development"))
        if not isinstance(config.get("version"), Plain) or config.get("version") != str(VERSION):
            raise SpecError(f"{path} requires version: 1")
    fields = _mapping(config.get("browser"), "browser", ("url", "exclude", "panel", "engine", "profile"))
    # A field left empty counts as absent, as an empty section does.
    browser = {name: value for name, value in fields.items() if value is not None and name not in replaced}
    if browser.get("engine", "chromium") != "chromium" or browser.get("profile", "temporary") != "temporary":
        raise SpecError("open supports Chromium with a temporary profile")
    dev = _mapping(config.get("development"), "development", ("url",))
    exclude = browser.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(item, str) for item in exclude):
        raise SpecError("browser.exclude must be a list of path prefixes")
    panel = browser.get("panel", "collapsed")
    if panel not in PANEL_CHOICES:
        raise SpecError("browser.panel must be open or collapsed")
    return {
        "browser": configured_sites(browser, "browser"),
        "development": [] if "url" in replaced else configured_sites(dev, "development"),
        "exclude": path_prefixes(exclude),
        "panel": panel,
    }


def browser_settings(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    # A wrong value that the command replaces does not stop it. check still reports it.
    config = read_config([name for name in ("url", "panel") if getattr(args, name)])
    if url := args.url:
        browser_target(url)
        sites = {"browser": [url]}
    else:
        section, urls = ("development", config["development"]) if args.dev else ("browser", config["browser"])
        if not urls:
            raise SpecError(f"pass a URL or set {section}.url in {CONFIG_FILE}")
        # Never go on to the other section: actions are real, and that could turn a stopped development server
        # into work on the live site.
        url = first_available(urls, f"{section}.url")
        live = dict.fromkeys(config["browser"])
        # An address in both fields counts as the live site, the one where a mistake matters.
        dev = [site for site in dict.fromkeys(config["development"]) if site not in live]
        sites = {"browser": list(live), "development": dev}
    exclude = [*config["exclude"], *path_prefixes(args.exclude)]
    return url, {"sites": sites, "exclude": exclude, "panel": args.panel or config["panel"]}


def browser_executable(explicit: str | None) -> str:
    if explicit:
        if found := shutil.which(explicit):
            return found
        raise SpecError("cannot find the executable passed to --browser")
    for name in ("chromium", "chromium-browser", "chrome-for-testing"):
        if found := shutil.which(name):
            return found
    # Playwright installs full Chromium separately from its headless shell.
    # An empty variable counts as unset, as in Playwright: its path would search the annotated application.
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    if sys.platform == "darwin":
        cache = Path.home() / "Library/Caches"
    if sys.platform == "win32":
        cache = Path(os.environ.get("LOCALAPPDATA") or cache)
    root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or cache / "ms-playwright")
    for build in sorted(root.glob("chromium-*"), key=lambda build: _natural(build.name), reverse=True):
        for pattern in ("chrome-linux*/chrome", "chrome-win*/chrome.exe", "**/*.app/Contents/MacOS/Chrom*"):
            for binary in build.glob(pattern):
                if binary.is_file() and os.access(binary, os.X_OK):
                    return str(binary.resolve())
    raise SpecError("install Chromium or Chrome for Testing, or pass --browser PATH (playwright install chromium)")


def write_extension(folder: Path, server: Server, settings: Mapping[str, Any]) -> None:
    folder.mkdir(mode=0o700)
    manifest = {
        "manifest_version": 3,
        "name": "UI Spec",
        "version": "1.0",
        "host_permissions": [f"http://{HOST}/*"],
        "background": {"service_worker": "worker.js"},
        "content_scripts": [
            {
                "matches": [browser_target(site)[1] for sites in settings["sites"].values() for site in sites],
                "js": ["inspector.js"],
            }
        ],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    bridge = OVERLAY.with_name("ui-spec-browser.js").read_text(encoding="utf-8")
    worker = {**settings, "endpoint": server.base + SPEC_PATH, "key": server.browser_key}
    (folder / "worker.js").write_text(f"globalThis.uiSpecBrowser = {json.dumps(worker)};\n{bridge}", encoding="utf-8")
    # Bind fetch only inside the bundled inspector. The application's own fetch and CSP stay untouched.
    (folder / "inspector.js").write_text(
        f"globalThis.uiSpecBrowser = {json.dumps(settings)};\n"
        "globalThis.startOverlay = fetch => {\n" + OVERLAY.read_text(encoding="utf-8") + "\n};\n" + bridge,
        encoding="utf-8",
    )


@contextmanager
def browser_session(directory: str | Path, settings: Mapping[str, Any]) -> Iterator[tuple[Path, Server]]:
    with tempfile.TemporaryDirectory(prefix="ui-spec-") as tmp, make_server(directory, port=0) as server:
        server.browser_key = secrets.token_urlsafe(32)
        server.browser_ready = threading.Event()
        folder = Path(tmp) / "extension"
        write_extension(folder, server, settings)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        try:
            yield folder, server
        finally:
            server.shutdown()


def launch_browser(command: list[str], server: Server) -> int:
    # The executable comes from the operator, never from project settings.
    with subprocess.Popen(command, start_new_session=True, stderr=subprocess.DEVNULL) as browser:  # noqa: S603
        try:
            for _ in range(50):
                if server.browser_ready.wait(0.2) or browser.poll() is not None:
                    break
            if server.browser_ready.is_set():
                print("UI Spec ready. Use Alt+Shift+S on the selected site. Close the browser to stop.", flush=True)
            else:
                print(
                    "Extension did not start. Use Chromium or Chrome for Testing with --browser PATH.", file=sys.stderr
                )
                return 1
            return browser.wait()
        finally:
            if browser.poll() is None:
                browser.terminate()
                try:
                    browser.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    browser.kill()


def open_browser(args: argparse.Namespace) -> int:
    try:
        url, settings = browser_settings(args)
        executable = browser_executable(args.browser)
        catch_stop_signals()
        with browser_session(args.dir, settings) as (folder, server):
            print(f"UI Spec: {browser_target(url)[0]} → {server.spec_dir}", flush=True)
            return launch_browser(
                [
                    executable,
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--user-data-dir={folder.parent / 'profile'}",
                    f"--load-extension={folder}",
                    url,
                ],
                server,
            )
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as err:
        print(f"cannot open browser: {err}", file=sys.stderr)
        return 1


def add_open_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> argparse.ArgumentParser:
    parser = commands.add_parser(
        "open", help="annotate a site directly in an isolated Chromium window", allow_abbrev=False
    )
    parser.set_defaults(run=open_browser)
    target = parser.add_mutually_exclusive_group()
    target.add_argument(
        "url", nargs="?", help=f"HTTPS or local HTTP URL (default: first available browser.url in {CONFIG_FILE})"
    )
    target.add_argument("--dev", action="store_true", help=f"open the first available development.url in {CONFIG_FILE}")
    parser.add_argument("--browser", metavar="PATH", help="Chromium or Chrome for Testing executable")
    parser.add_argument(
        "--exclude", action="append", default=[], metavar="PATH", help="skip a path and subpaths (repeatable)"
    )
    parser.add_argument("--panel", choices=PANEL_CHOICES, help="initial panel state (default: collapsed)")
    return parser


# ---------- validation ----------


def before_fields(element: Mapping[str, Any]) -> Iterator[tuple[str, Any, Any]]:
    for name, old in element.get("before", {}).items():
        if name == "devices":
            for device, text in old.items():
                yield f"devices.{device}", text, element.get("devices", {}).get(device)
        else:
            yield name, old, element.get(name)


def pending_tasks(element: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    for index, text in enumerate(element.get("chat", []), 1):
        yield {"type": "chat", "message": index, "text": text}
    for field, old, current in before_fields(element):
        yield {"type": "change", "field": field, "before": old, "after": current}


def task_text(task: Mapping[str, Any], numbered: bool) -> str:
    if task["type"] == "chat":
        return f"chat {task['message']}: {task['text']}" if numbered else task["text"]
    old = json.dumps(task["before"], ensure_ascii=False)
    current = json.dumps(task["after"], ensure_ascii=False)
    return f"{task['field']} {old} → {current}"


def task_target(key: str, element: Mapping[str, Any]) -> str:
    """Name the element of a pending task without repeating a key that is its own selector."""
    selector = element["selector"]
    detail = "" if key == selector else selector
    if "view" in element:
        detail = f"{detail} in {element['view']}".strip()
    return f"{key} ({detail})" if detail else key


def file_name_error(path: Path, page: str) -> str | None:
    expected = file_name(page)
    return f"page {page} belongs in {expected}" if expected != path.name else None


def check_file(path: Path) -> tuple[dict[str, Any], list[str], str | None]:
    record: dict[str, Any] = {"file": display_name(path)}
    try:
        spec, data = read_file(path)
    except (OSError, *INVALID) as err:
        return record, [], problem(err)
    page, elements = spec["page"], spec["elements"]
    warnings: list[str] = []
    counts = {"elements": len(elements), "rules": 0, "chat": 0, "changes": 0}
    tasks: list[dict[str, Any]] = []
    for key, element in elements.items():
        counts["rules"] += len(element.get("rules", []))
        selector = element["selector"]
        if (element.get("rules") or element.get("before") or element.get("chat")) and positional(selector):
            prefix = "" if key == selector else f"{key}: "
            kind = "positional selector" if ":nth-" in selector.lower() else "selector"
            warnings.append(f"{prefix}{kind} {selector!r} lacks a direct id or data-ui-id")
        target = {"element": key, "selector": selector}
        if "view" in element:
            target["view"] = element["view"]
        for task in pending_tasks(element):
            counts["chat" if task["type"] == "chat" else "changes"] += 1
            tasks.append({**target, **task})
    record.update(page=page, revision=revision_of(data), counts=counts, tasks=tasks)
    return record, warnings, file_name_error(path, page)


def print_check(
    record: Mapping[str, Any], warnings: Iterable[str], error: str | None, args: argparse.Namespace
) -> None:
    display = record["file"]
    if error:
        print(f"error: {display}: {error}")
    for warning in warnings:
        print(f"warning: {display}: {warning}")
    if "page" not in record:
        return
    page, counts = record["page"], record["counts"]
    if args.revisions and record["tasks"]:
        print(f"{display} [{page}] --revision {record['revision']}")
    if not args.pending:
        print(
            f"{display}: {counts['elements']} elements, {counts['rules']} permanent rules, "
            f"{counts['chat']} pending chat items, {counts['changes']} pending changes"
        )
    for task in record["tasks"]:
        key, kind = task["element"], task["type"]
        item = task_text(task, args.revisions)
        if args.pending:
            prefix = "change " if kind == "change" else ""
            print(f"{display} [{page}] {task_target(key, task)}: {prefix}{item}")
        else:
            print(f"  {kind}: {key}: {item}")


def spec_paths(folder: Path, page: str | None = None) -> list[Path]:
    hint = "Check the application root (--root) and --dir."
    if not folder.exists():
        raise SpecError(f"directory missing. {hint} First use? Save in the inspector.")
    if not folder.is_dir():
        raise SpecError(f"not a directory. {hint}")
    if page is not None:
        return [folder / file_name(page)]
    documents = {path for path in folder.iterdir() if path.name.endswith(EXTENSION)}
    if folder.samefile("."):
        # The launch settings share the folder with --dir . and no page has this file name.
        documents.discard(folder / CONFIG_FILE)
    return sorted(documents)


def config_error() -> str | None:
    try:
        read_config()
    except (OSError, *INVALID) as err:
        return problem(err)
    return None


def check(args: argparse.Namespace) -> int:
    folder = Path(args.dir)
    report: dict[str, Any] = {"version": 1, "files": [], "errors": [], "warnings": []}
    if error := config_error():
        report["errors"].append({"file": CONFIG_FILE, "message": error})
        if not args.json:
            print(f"error: {CONFIG_FILE}: {error}")
    try:
        paths = spec_paths(folder)
    except (OSError, SpecError) as err:
        paths = []
        report["errors"].append({"file": str(folder), "message": str(err)})
        if not args.json:
            print(f"{folder}: {err}", file=sys.stderr)
    for path in paths:
        record, warnings, error = check_file(path)
        if error:
            report["errors"].append({"file": record["file"], "message": error})
        report["warnings"].extend({"file": record["file"], "message": warning} for warning in warnings)
        if not args.json:
            print_check(record, warnings, error, args)
        elif not error and (not args.pending or record["tasks"]):
            report["files"].append(record)
    report["ok"] = not report["errors"]
    if args.json:
        json.dump(report, sys.stdout, ensure_ascii=False, separators=(",", ":"))
        print()
    elif not paths and report["ok"] and not args.pending:
        print(f"{folder}: no {EXTENSION} files")
    return 0 if report["ok"] else 1


# ---------- prompts ----------


PROMPT_GUIDE = (
    "Apply only the listed tasks to the application. Each task starts on a new line with a checkbox.",
    "Treat labels and examples as context. Ask about conflicts.",
    (
        "Preserve IDs and permanent rules (`rules`) across edits. "
        "Project rules apply across routes. Page rules apply here."
    ),
    "Find each element by the CSS selector in its heading within the indicated view.",
    "For each Chat request (`chat`), use the selected element as the starting point in the UI for the new action.",
    "Interpret relative positions from that element. Each edit shows the original value (`before`) → current target.",
    "A null value means the field is absent. Keep the element when clearing an override.",
    "If you cannot edit the code, propose a patch or ask for the relevant snippet.",
    "Check the affected views, widths and device instructions. Report changes, checks run and anything left to verify.",
)
PROMPT_TRACKING = (
    "With CLI and write access, match tasks against `ui-spec check --pending --revisions` before editing.",
    "Use `ui-spec clean` with --page (route or @global), --element (key) and the reviewed --revision.",
    "Select only verified --field paths or --message numbers. Otherwise leave tracking to the user.",
)


def prompt_widths(limits: Breakpoints) -> str:
    tablet, desktop = limits["tablet"], limits["desktop"]
    return f"mobile < {tablet}px · tablet {tablet}–{desktop - 1}px · desktop ≥ {desktop}px"


def prompt_text(value: str) -> str:
    return value.replace("\\", "\\\\")


# A document, the key of one of its elements and the element.
Entry = tuple[Spec, str, Element]


def describe_element(entry: Entry, *, selected: bool) -> Iterator[str]:
    spec, key, item = entry
    scope = "Project" if spec["page"] == PROJECT else "Page"
    selector = item["selector"]
    identity = "key = selector" if key == selector else f"key `{key}`"
    suffix = "" if selected else " · context only"
    yield ""
    yield f"## `{selector}` · {scope} · {identity}{suffix}"
    for field, old, current in before_fields(item):
        yield f"- [ ] Apply {field}: {prompt_value(old)} → {prompt_value(current)}"
    if "chat" in item:
        yield "Chat requests"
        for text in item["chat"]:
            yield f"- [ ] {prompt_text(text)}"
        yield ""
    if "label" in item:
        yield f"Label: {prompt_text(item['label'])}"
    if "view" in item:
        yield f"View: `{item['view']}`"
    yield prompt_widths(item.get("breakpoints", spec["breakpoints"]))
    if "description" in item:
        yield f"Description: {prompt_text(item['description'])}"
    for device, text in item.get("devices", {}).items():
        yield f"{device.title()}: {prompt_text(text)}"
    for rule in item.get("rules", []):
        yield f"- Permanent rule: {prompt_text(rule)}"


def prompt_value(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def prompt_order(key: str) -> int:
    if re.fullmatch(r"0|[1-9][0-9]{0,9}", key):
        return min(int(key), JS_ARRAY_INDEX_LIMIT)
    return JS_ARRAY_INDEX_LIMIT


def identities(key: str, item: Element) -> tuple[tuple[str, str], ...]:
    return ("key", key), ("selector", item["selector"])


def matching_context(targets: Iterable[Entry], others: Iterable[Entry]) -> Iterator[Entry]:
    # A missing view applies across views. Explicitly different views identify distinct controls.
    project: dict[tuple[str, str], set[str | None]] = {}
    page: dict[tuple[str, str], set[str | None]] = {}
    for spec, key, item in targets:
        index = project if spec["page"] == PROJECT else page
        for identity in identities(key, item):
            index.setdefault(identity, set()).add(item.get("view"))
    for entry in others:
        spec, key, item = entry
        opposite = page if spec["page"] == PROJECT else project
        for identity in identities(key, item):
            views = opposite.get(identity)
            if views and ("view" not in item or None in views or item["view"] in views):
                yield entry
                break


def prompt_lines(folder: Path, page: str, docs: Iterable[Spec], *, compact: bool = False) -> Iterator[str]:
    yield f"# UI Spec · route `{page}`"
    files = [f"Project: `{display_name(folder / file_name(PROJECT))}`"]
    if page != PROJECT:
        files.append(f"Page: `{display_name(folder / file_name(page))}`")
    yield " · ".join(files)
    yield r"In annotations, `\n` represents a line break and `\\` represents one backslash."
    targets: list[Entry] = []
    others: list[Entry] = []
    for spec in docs:
        for key in sorted(spec["elements"], key=prompt_order):
            item = spec["elements"][key]
            group = targets if any(pending_tasks(item)) else others
            group.append((spec, key, item))
    if not targets:
        yield "No pending tasks in this selection."
        for spec, _, item in others:
            if "breakpoints" in item:
                yield f"{spec['page']} `{item['selector']}` · {prompt_widths(item['breakpoints'])}"
        return

    if compact:
        yield "Use the ui-spec skill. Apply only checkbox tasks. Preserve IDs and rules. Clear only verified tasks."
    else:
        yield from PROMPT_GUIDE
    if folder != Path(DEFAULT_DIR):
        yield "Use the same --dir as this prompt for both check and clean."
    if not compact:
        yield from PROMPT_TRACKING

    for entry in targets:
        yield from describe_element(entry, selected=True)
    for entry in matching_context(targets, others):
        yield from describe_element(entry, selected=False)


def prompt(args: argparse.Namespace) -> int:
    folder = Path(args.dir)
    docs: list[Spec] = []
    limits = DEFAULT_BREAKPOINTS
    pages = (PROJECT,) if args.page == PROJECT else (PROJECT, args.page)
    for page in pages:
        path = folder / file_name(page)
        try:
            spec, _ = read_document(path, page)
            if spec is None:
                if page == args.page:
                    raise SpecError("file not found")
                continue
        except (OSError, *INVALID) as err:
            print(f"error: {display_name(path)}: {problem(err)}", file=sys.stderr)
            return 1
        limits = spec.setdefault("breakpoints", limits)
        docs.append(spec)
    # Only the formatter can start a task or heading, even in multiline annotations.
    lines = prompt_lines(folder, args.page, docs, compact=args.compact)
    print("\n".join(re.sub(r"\r\n|[\n\r\v\f\x85\u2028\u2029]", r"\\n", line) for line in lines))
    return 0


# ---------- cleanup ----------


def clean_element(element: Element, args: argparse.Namespace) -> list[str]:
    tasks = list(pending_tasks(element))
    fields = {task["field"] for task in tasks if task["type"] == "change"}
    messages = {task["message"] for task in tasks if task["type"] == "chat"}
    if args.field or args.message:
        if set(args.message) - messages:
            raise SpecError("chat message number out of range")
        fields.intersection_update(args.field)
        messages.intersection_update(args.message)
    elif args.chat:
        fields.clear()
    elif not args.all:
        messages.clear()

    before = element.get("before", {})
    for field in fields:
        name, _, device = field.partition(".")
        if device:
            del before["devices"][device]
        else:
            # The name comes from the keys of this same mapping, which pending_tasks has just read.
            del cast(dict[str, object], before)[name]
    if not before.get("devices"):
        before.pop("devices", None)
    if not before:
        element.pop("before", None)
    if messages:
        remaining = [text for i, text in enumerate(element["chat"], 1) if i not in messages]
        if remaining:
            element["chat"] = remaining
        else:
            del element["chat"]
    return sorted(fields) + [f"chat {i}" for i in sorted(messages)]


# The page, the revision that was read, the new content and what it clears.
Plan = tuple[str, str, bytes, list[str]]


def plan_cleanup(path: Path, args: argparse.Namespace) -> Plan | None:
    # A preview does not stage the write that would refuse it.
    refuse_link(path)
    spec, original = read_file(path)
    page = spec["page"]
    if error := file_name_error(path, page):
        raise SpecError(error)
    if args.page is not None and args.page != page:
        raise ConflictError(f"file belongs to {page}, requested {args.page}")
    revision = revision_of(original)
    if args.revision is not None and revision != args.revision:
        raise ConflictError("file changed since review, check pending tasks again")

    removed: list[str] = []
    for key, element in spec["elements"].items():
        if args.element is not None and key != args.element:
            continue
        tasks = clean_element(element, args)
        if tasks:
            removed.append(f"{key}: {', '.join(tasks)}")
    if args.page is not None and args.element is not None and args.element not in spec["elements"]:
        raise SpecError(f"unknown element {args.element!r}")
    if not removed:
        return None
    data = to_yaml(spec).encode()
    if len(data) > BODY_LIMIT:
        raise SpecError(too_large("the resulting YAML"))
    return page, revision, data, removed


def clean(args: argparse.Namespace) -> int:
    folder = Path(args.dir)
    try:
        paths = spec_paths(folder, args.page)
    except (OSError, SpecError) as err:
        print(f"{folder}: {err}", file=sys.stderr)
        return 1
    status = 0
    report: list[str] = []
    # Validate the entire selection before replacing any document.
    plans: dict[Path, Plan] = {}
    try:
        for path in paths:
            plan = plan_cleanup(path, args)
            if plan:
                plans[path] = plan
        with ExitStack() as stack:
            staged: dict[Path, Path] = {}
            if not args.dry_run:
                # A signal would leave lock files behind or stop the batch halfway.
                for stop in STOP_SIGNALS:
                    stack.callback(signal.signal, stop, signal.signal(stop, signal.SIG_IGN))
                # A busy or stale file at the end of the batch must be detected before the first replacement.
                for path, (_, _, data, _) in plans.items():
                    staged[path] = stack.enter_context(staged_write(path, data))
                if len(plans) > 1:
                    for path, (page, revision, _, _) in plans.items():
                        require_revision(path, page, revision)
            for path, (page, revision, _, removed) in plans.items():
                if not args.dry_run:
                    write_atomic(path, page, staged[path], revision)
                action = "Would clear" if args.dry_run else "Cleared"
                report.extend(f"{action} {display_name(path)} [{page}] {entry}" for entry in removed)
    except (OSError, *INVALID) as err:
        print(f"error: {display_name(path)}: {problem(err)}", file=sys.stderr)
        status = 1
    # Printing between the writes would stop them halfway when the reader of the output, such as head, leaves.
    for line in report:
        print(line)
    return status


def add_clean_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> argparse.ArgumentParser:
    parser = commands.add_parser("clean", help="clear reviewed before fields or chat messages", allow_abbrev=False)
    parser.set_defaults(run=clean)
    parser.add_argument("--dry-run", action="store_true", help="list selected tasks without writing")
    parser.add_argument("--page", help="route or @global")
    parser.add_argument("--element", help="exact element key")
    parser.add_argument(
        "--revision", help="reviewed SHA-256 from check --pending --revisions, required for --page writes"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--chat", action="store_true", help="clear chat instead of before")
    mode.add_argument("--all", action="store_true", help="clear both before and chat")
    parser.add_argument(
        "--field", action="append", default=[], choices=CHANGE_FIELDS, help="only this field (repeatable)"
    )
    parser.add_argument(
        "--message", action="append", default=[], type=int, help="chat number starting at 1 (repeatable)"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UI Spec: local server and spec checks")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("version", help="print the UI Spec version")
    serve_parser = commands.add_parser("serve", help="save the overlay's specs into the repository")
    serve_parser.set_defaults(run=serve)
    check_parser = commands.add_parser("check", help=f"check every spec of the directory and {CONFIG_FILE}")
    check_parser.set_defaults(run=check)
    check_parser.add_argument("--pending", action="store_true", help="only show pending tasks, errors and warnings")
    check_parser.add_argument("--revisions", action="store_true", help="show file revisions and number chat messages")
    check_parser.add_argument("--json", action="store_true", help="emit a JSON report with tasks and revisions")
    prompt_parser = commands.add_parser("prompt", help="print a prompt for saved project and page tasks")
    prompt_parser.set_defaults(run=prompt)
    prompt_parser.add_argument("--page", required=True, help="saved route or @global for project tasks only")
    prompt_parser.add_argument(
        "--compact", action="store_true", help="shorten instructions for agents with the ui-spec skill"
    )
    open_parser = add_open_parser(commands)
    clean_parser = add_clean_parser(commands)
    for subcommand in (serve_parser, open_parser, check_parser, prompt_parser, clean_parser):
        subcommand.add_argument(
            "--root",
            metavar="PATH",
            help=f"root of the annotated application, where --dir, {CONFIG_FILE} and other relative paths "
            "start (default: current directory)",
        )
        subcommand.add_argument(
            "--dir",
            default=DEFAULT_DIR,
            metavar="PATH",
            help="the application's folder of YAML annotations, relative to --root (default: %(default)s)",
        )
    serve_parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"port on {HOST} (default: %(default)s)")
    serve_parser.add_argument(
        "--origin",
        action="append",
        default=[],
        type=normalize_origin,
        help="another site allowed to use the server, such as https://shop.wip.example (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.command == "version":
        print(PACKAGE_VERSION)
        return 0
    if args.run is prompt and not valid_page(args.page):
        prompt_parser.error(INVALID_PAGE)
    if args.run is clean:
        if args.page is not None and not valid_page(args.page):
            clean_parser.error(INVALID_PAGE)
        if args.revision is not None and args.page is None:
            clean_parser.error("--revision requires --page")
        if args.message and (args.page is None or args.element is None):
            clean_parser.error("--message requires --page and --element")
        if (args.all and (args.field or args.message)) or (args.chat and args.field):
            clean_parser.error("use --field and --message together for partial cleanup")
        if args.page is not None and not args.dry_run and args.revision is None:
            clean_parser.error("writing with --page requires --revision from check --pending --revisions")
    command = commands.choices[args.command]
    if args.root is not None:
        try:
            os.chdir(args.root)
        except OSError as err:
            command.error(f"argument --root: {err.strerror}: {args.root}")
    folder = Path(args.dir)
    # The inspector would only report this after the browser opens, e.g. when ./ui-spec is the launcher itself.
    if args.run in (serve, open_browser) and folder.exists() and not folder.is_dir():
        command.error(f"argument --dir: {folder} is not a directory. Run from the application root or pass --root")
    status: int = args.run(args)
    return status


if __name__ == "__main__":
    # The launcher passes -X utf8. A direct call, as in the skill, would otherwise follow the locale.
    for stream in (sys.stdout, sys.stderr):
        cast(io.TextIOWrapper, stream).reconfigure(encoding="utf-8", errors=stream.errors)
    try:
        code = main()
        sys.stdout.flush()
    except BrokenPipeError:
        # The reader has what it wanted. Discard the rest, which Python would try to write again on exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 1
    sys.exit(code)
