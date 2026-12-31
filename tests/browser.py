"""Run the Chromium inspector tests with python3 -IB tests/browser.py."""

import contextlib
import functools
import http.server
import importlib.util
import io
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from playwright.sync_api import Error, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_MS = 4000
PHONE = {"width": 390, "height": 844}
PAGE_REQUESTS = "**/ui-spec?page=*with-script*"
# Cases that the helper and the inspector must decide alike. test_ui_spec.py reads them too.
PARITY = json.loads((ROOT / "tests/parity.json").read_text(encoding="utf-8"))
# Layouts where the pointer, the browser and the measures of an element disagree. Every element has an id, which starts
# with no- if it shows nothing.
LAYOUTS = """<main id="layouts">
    <p id="start">Start</p>
    <div id="no-empty" style="display:contents"> </div>
    <div id="no-dialog" style="display:contents"><dialog id="no-closed">Closed</dialog></div>
    <p id="no-hidden" hidden>Hidden</p>
    <section id="faded" style="opacity:0">Appears on scroll</section>
    <div id="invisible" style="visibility:hidden">
        <p id="no-part">Hidden</p><p id="shown" style="visibility:visible">Shown</p>
    </div>
    <div id="text" style="display:contents">Only text</div>
    <form id="form">
        <input id="field" name="firstElementChild"><button id="off" name="nextElementSibling" disabled>Off</button>
    </form>
    <details id="details">
        <summary id="summary">Summary</summary>
        <div id="no-folded" style="display:contents"><p id="no-inside">Folded</p></div>
    </details>
    <svg id="svg" width="40" height="40"><g id="group"><rect id="rect" width="40" height="40"/></g></svg>
    <div id="stack" style="position:relative;height:40px">
        <button id="below">Below</button><div id="cover" style="position:absolute;inset:0"></div>
    </div>
    <nav id="menu" style="position:absolute;right:-300px;width:300px;height:40px">Out of view</nav>
    <div id="slides" style="display:flex;overflow:hidden;width:200px">
        <p id="slide" style="flex:none;width:200px">One</p><p id="next-slide" style="flex:none;width:200px">Two</p>
    </div>
    <div id="list" style="height:100px;overflow:auto;scroll-behavior:smooth">
        <p id="row" style="height:2000px">First</p>
        <div id="wrapper" style="display:contents"><p id="last-row">Last</p></div>
    </div>
    <div id="gap" style="height:2000px">Gap</div>
    <div id="tall" style="display:contents"><div id="tall-box" style="height:3000px">Taller than the window</div></div>
    <p id="end">End</p>
</main>"""
module = importlib.util.spec_from_file_location("ui_spec", ROOT / "skills/ui-spec/scripts/ui-spec.py")
ui = importlib.util.module_from_spec(module)
module.loader.exec_module(ui)


def read_spec(path):
    return ui.parse_yaml(path.read_text())


def write_spec(path, doc):
    path.write_text(ui.to_yaml(ui.normalize(doc)))


class Overlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch()
        cls.addClassCleanup(cls.browser.close)
        cls.enterClassContext(mock.patch.object(http.server.BaseHTTPRequestHandler, "log_message", lambda *_: None))

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.specs = folder / "ui-spec"
        shutil.copytree(ROOT / "ui-spec", self.specs)
        self.page_file = self.specs / "with-script_html.yaml"
        self.project_file = self.specs / "@global.yaml"
        self.site = site = folder / "demo"
        shutil.copytree(ROOT / "demo", site)
        api = self.enterContext(ui.make_server(self.specs, port=0))
        self.api = api.base
        default_base = f"http://{ui.HOST}:{ui.DEFAULT_PORT}"
        for path in site.glob("*.html"):
            path.write_text(path.read_text().replace(default_base, api.base))
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
        server = self.enterContext(http.server.ThreadingHTTPServer((ui.HOST, 0), handler))
        for instance in (api, server):
            threading.Thread(
                target=instance.serve_forever,
                kwargs={"poll_interval": 0.02},
                daemon=True,
            ).start()
            self.addCleanup(instance.shutdown)
        self.base = f"http://{ui.HOST}:{server.server_port}"

    def new_page(self, **options):
        page = self.browser.new_page(**options)
        self.addCleanup(page.close)
        page.set_default_timeout(TIMEOUT_MS)
        return page

    def open(self, path="/with-script.html", panel=True, config=None, **options):
        page = self.new_page(**options)
        if config or not panel:
            settings = {**(config or {}), "ui": panel}
            page.add_init_script("window.UISpecConfig = " + json.dumps(settings))
        page.goto(self.base + path)
        if path == "/":
            page.add_script_tag(path=str(ui.OVERLAY))
        if panel:
            page.evaluate("UISpec.open()")
        page.evaluate("UISpec.ready")
        return page

    def save(self, page, status="Saved to"):
        page.click("[data-act=save]")
        expect(page.locator(".stt")).to_contain_text(status)

    def reload(self, page):
        page.click("[data-act=reload]")
        page.evaluate("UISpec.ready")

    def inspect(self, page, target):
        page.click("[data-act=inspect]")
        page.click(target)

    def hold_request(self, page, action):
        """Return the page request of a panel action before it reaches the server."""
        held = []
        page.route(PAGE_REQUESTS, held.append, times=1)
        page.click(f"[data-act={action}]")
        for _ in range(400):
            if held:
                return held.pop()
            page.wait_for_timeout(10)
        return self.fail(f"no request after {action}")

    def capture_clipboard(self, page):
        page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
            value: {writeText: async text => { window.copied = text; }}
        })""")

    def publish_module(self):
        """Serve the npm entry point at the path that it has in the package, next to the demo."""
        for path in ("src/index.js", "skills/ui-spec/scripts/ui-spec-overlay.js"):
            target = self.site / path
            target.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / path, target)

    def test_module_initialization_uses_one_panel_and_waits_for_both_documents(self):
        p = self.new_page()
        self.publish_module()
        p.goto(self.base + "/")
        result = p.evaluate(
            """async endpoint => {
                const {initUISpec} = await import('/src/index.js');
                const [a, b] = await Promise.all([initUISpec({endpoint}), initUISpec()]);
                a.open();
                return [a === b, a.error, a.data.elements.pay.selector, a.project.elements.total.selector];
            }""",
            self.api + "/ui-spec",
        )
        self.assertEqual(result, [True, None, "#pay", "#total"])
        package = json.loads((ROOT / "package.json").read_text())
        self.assertEqual(p.evaluate("UISpec.version"), package["version"])
        self.assertEqual(p.evaluate("[UISpec.data.version, UISpec.project.version]"), [1, 1])
        expect(p.locator("#uispec-host")).to_have_count(1)
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "Send a receipt")
        self.save(p)
        item = read_spec(self.specs / "index.yaml")["elements"]["pay"]
        self.assertEqual(item["description"], "Send a receipt")

    def test_module_initialization_can_be_retried_after_a_failed_download(self):
        p = self.new_page()
        self.publish_module()
        p.route("**/ui-spec-overlay.js", lambda route: route.abort(), times=1)
        p.goto(self.base + "/")
        attempts = p.evaluate("""async () => {
            const {initUISpec} = await import('/src/index.js');
            const attempt = () => initUISpec({ui: false}).then(api => api === window.UISpec, () => 'failed');
            return [await attempt(), await attempt()];
        }""")
        self.assertEqual(attempts, ["failed", True])

    def test_mark_opens_the_saved_key_and_keeps_other_drafts(self):
        path = self.page_file
        doc = read_spec(path)
        key = 'sale "EUR" & tax'
        doc["elements"][key] = {"selector": "#discount", "label": "Discount"}
        write_spec(path, doc)
        p = self.open()
        p.evaluate("""() => {
            window.checkoutClicks = 0;
            document.querySelector('#checkout').onclick = () => ++window.checkoutClicks;
        }""")
        pay = p.get_by_role("button", name="Edit Pay button", exact=True)
        self.assertEqual(pay.count(), 1)
        pay.click()
        expect(p.locator(".es")).to_have_text("#pay")
        expect(p.locator("[data-f=description]")).to_be_focused()
        p.click("[data-t=chat]")
        p.fill("[data-b=chat]", "Keep this draft")
        p.get_by_role("button", name="Edit Discount", exact=True).click()
        expect(p.locator(".es")).to_have_text("#discount")
        p.fill("[data-f=description]", "Check the discount")
        elements = p.evaluate("UISpec.data.elements")
        self.assertEqual(elements[key]["description"], "Check the discount")
        self.assertNotIn("discount", elements)
        pay.click()
        p.click("[data-t=chat]")
        expect(p.locator("[data-b=chat]")).to_have_value("Keep this draft")
        self.assertEqual(p.evaluate("window.checkoutClicks"), 0)
        p.click("#discount")
        self.assertEqual(p.evaluate("window.checkoutClicks"), 1)
        p.evaluate("UISpec.close()")
        expect(p.locator(".mk")).to_have_count(0)

    def test_inspector_reuses_custom_keys_and_avoids_key_collisions(self):
        path = self.page_file
        doc = read_spec(path)
        elements = doc["elements"]
        elements["payment-action"] = elements.pop("pay")
        elements["discount"] = {"selector": "#amount", "description": "Order amount"}
        write_spec(path, doc)
        p = self.open()
        self.inspect(p, "#pay")
        expect(p.locator("[data-f=description]")).to_have_value(elements["payment-action"]["description"], timeout=1000)
        p.fill("[data-f=description]", "Send once")
        self.inspect(p, "#discount")
        expect(p.locator(".es")).to_have_text("#discount")
        p.fill("[data-f=description]", "Discount percentage")
        self.save(p)
        saved = read_spec(path)["elements"]
        self.assertNotIn("pay", saved)
        self.assertEqual(saved["payment-action"]["description"], "Send once")
        self.assertEqual(saved["discount"], elements["discount"])
        self.assertEqual(saved["#discount"]["selector"], "#discount")
        self.assertEqual(saved["#discount"]["description"], "Discount percentage")

    def test_selection_finds_elements_with_names_that_need_care_in_a_selector(self):
        p = self.open("/")
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <section style="padding-top:120px"><o:p class="prefixed">Pasted</o:p>
            <svg width="200" height="40"><foreignObject width="200" height="40">
                <span class="foreign">Label</span></foreignObject></svg></section>`)""")
        for target, name in ((".prefixed", r"o\:p"), (".foreign", "foreignObject")):
            with self.subTest(target=target):
                self.inspect(p, target)
                selector = p.locator(".es").inner_text()
                self.assertIn(name, selector)
                chosen = p.locator(target).element_handle()
                self.assertTrue(chosen.evaluate("(el, css) => document.querySelector(css) === el", selector))

    def test_selection_inside_a_shadow_tree_uses_its_host(self):
        p = self.open("/")
        p.evaluate("""() => {
            document.body.insertAdjacentHTML('afterbegin',
                '<div><button>Another button</button></div><x-card id="card"></x-card>');
            const root = document.querySelector('#card').attachShadow({mode: 'open'});
            root.innerHTML = '<div style="padding-top:120px"><button>Buy</button></div>';
        }""")
        self.inspect(p, "text=Buy")
        expect(p.locator(".es")).to_have_text("#card")
        expect(p.locator(".ek")).to_contain_text("x-card#card")

    def test_fields_named_like_a_property_do_not_break_the_selectors_of_their_form(self):
        p = self.open("/")
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `<form style="padding-top:120px">
            <input name="id"><input name="children"><button type="button">Add</button>
            <button type="button">Remove</button></form>`)""")
        self.inspect(p, "text=Remove")
        expect(p.locator(".es")).to_have_text("body > form:nth-of-type(1) > button:nth-of-type(2)")
        p.click("[data-act=parent]")
        expect(p.locator(".es")).to_have_text("body > form:nth-of-type(1)")
        expect(p.locator(".ek")).to_contain_text("form ·")

    def test_panel_warns_when_a_selector_matches_several_elements(self):
        p = self.open("/")
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `<div style="padding-top:120px">
            <b id="price">First</b></div>`)""")
        repeated = p.locator(".warn", has_text="Several elements match")
        self.inspect(p, "#price")
        expect(p.locator(".es")).to_have_text("#price")
        expect(repeated).to_have_count(0)
        # The page repeats the id once the selector is saved.
        p.evaluate("""() => {
            document.querySelector('#price').insertAdjacentHTML('afterend', '<b id="price">Second</b>');
            document.body.click();
        }""")
        expect(repeated).to_have_count(1)
        self.inspect(p, "text=First")
        expect(p.locator(".es")).to_have_text("#price")
        self.inspect(p, "text=Second")
        expect(p.locator(".es")).to_have_text("body > div > b:nth-of-type(2)")
        expect(repeated).to_have_count(0)

    def test_a_repeated_id_does_not_identify_an_element(self):
        p = self.open("/")
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `<main style="padding-top:120px">
            <p id="row"><b id="price">First</b></p>
            <p id="row"><b id="price">Second</b> <i>Each</i> <u id="price" data-ui-id="tax">Tax</u></p>
            <section role="tabpanel" id="panel"><b id="total">Third</b></section>
            <section role="tabpanel" id="panel"><b id="total">Fourth</b></section></main>`)""")
        for text, selector in (
            ("Second", "body > main > p:nth-of-type(2) > b"),
            ("Each", "#row > i"),
            ("Tax", '[data-ui-id="tax"]'),
            ("Fourth", "body > main > section:nth-of-type(2) > b"),
        ):
            with self.subTest(text):
                self.inspect(p, f"text={text}")
                # A view would follow the selector.
                expect(p.locator(".es")).to_have_text(selector)
                expect(p.locator(".ek")).to_contain_text(text)
                self.assertEqual(p.evaluate("css => document.querySelector(css).textContent", selector), text)
        p.click("[data-act=tab][data-t=chat]")
        p.click("[data-act=pick]")
        p.click("text=Second")
        expect(p.locator("[data-b=chat]")).to_have_value("`body > main > p:nth-of-type(2) > b` ")

    def test_selection_prefers_the_entry_saved_without_a_view(self):
        elements = {
            "wide": {"selector": "#pay", "view": "body", "description": "Written by hand"},
            "pay": {"selector": "#pay", "description": "Saved by the inspector"},
        }
        p = self.open("/", config={"seed": {"elements": elements}})
        self.inspect(p, "#pay")
        expect(p.locator("[data-f=description]")).to_have_value("Saved by the inspector")

    def test_hidden_elements_have_no_mark_in_the_oldest_supported_browsers(self):
        hidden = {"display": "none", "visibility": "hidden", "opacity": "0"}
        elements = {name: {"selector": f"#{name}"} for name in ("shown", *hidden)}
        for browser, script in {
            "current": "",
            # Chrome 105 to 120 and Firefox 106 to 121 ignore the later names of the options.
            "first options": """() => {
                const check = Element.prototype.checkVisibility;
                Element.prototype.checkVisibility = function ({checkOpacity, checkVisibilityCSS}) {
                    return check.call(this, {checkOpacity, checkVisibilityCSS});
                };
            }""",
            # Firefox 103 to 105 and Safari 16.4 to 17.3.
            "no method": "() => { delete Element.prototype.checkVisibility; }",
        }.items():
            with self.subTest(browser):
                p = self.new_page()
                p.goto(self.base + "/")
                p.evaluate(
                    """([hidden, seed]) => {
                        for (const [id, style] of Object.entries({shown: '', ...hidden})) {
                            const button = document.createElement('button');
                            Object.assign(button, {id, textContent: id, style: style && `${id}:${style}`});
                            document.querySelector('h1').append(button);
                        }
                        window.UISpecConfig = {seed};
                    }""",
                    [hidden, {"elements": elements}],
                )
                if script:
                    p.evaluate(script)
                p.add_script_tag(path=str(ui.OVERLAY))
                p.evaluate("UISpec.open()")
                expect(p.locator(".mk")).to_have_text(["shown"])

    def test_repeated_selectors_stay_in_their_saved_views(self):
        path = self.specs / "tabs_html.yaml"
        data = read_spec(path)
        selector = '[data-ui-id="confirm"]'
        for name in ("payment", "shipping"):
            data["elements"][name] = {
                "selector": selector,
                "view": f"#panel-{name}",
                "label": f"Confirm {name}",
                "description": name,
            }
        write_spec(path, data)
        p = self.open("/tabs.html")
        p.evaluate("""() => {
            for (const name of ['payment', 'shipping']) {
                const b = document.createElement('button');
                b.dataset.uiId = 'confirm';
                b.textContent = 'Confirm ' + name;
                document.querySelector('#panel-' + name).prepend(b);
            }
        }""")
        p.click("#tab-shipping")
        self.inspect(p, f"#panel-shipping {selector}")
        self.assertEqual(p.input_value("[data-f=description]"), "shipping")
        expect(p.locator(".ek")).to_contain_text("Confirm shipping")
        expect(p.get_by_role("button", name="Edit Confirm shipping")).to_have_count(1)
        expect(p.get_by_role("button", name="Edit Confirm payment")).to_have_count(0)
        p.fill("[data-f=description]", "Check the address")
        self.save(p)
        saved = read_spec(path)["elements"]
        self.assertEqual(saved["payment"], data["elements"]["payment"])
        self.assertEqual(saved["shipping"]["description"], "Check the address")
        p.evaluate("document.querySelector('#panel-shipping').remove()")
        p.click("[data-act=list]")
        expect(p.locator("[data-k=shipping] .rs")).to_contain_text("not on the page")
        p.click("[data-k=shipping]")
        expect(p.locator(".warn")).to_contain_text("Not on the page")

    def test_filter_the_elements_by_text_and_pending_work(self):
        doc = read_spec(self.page_file)
        doc["elements"] |= {
            "discount": {"selector": "#discount", "label": "Descuento Ñ", "chat": ["Add a hint"]},
            "main > h1": {"selector": "main > h1", "before": {"description": "Old"}},
            "tab": {"selector": ".tab", "view": "#Panel-Payment", "chat": ["Bigger"]},
        }
        write_spec(self.page_file, doc)
        p = self.open()
        rows = p.locator(".list .rk")
        names = ["Descuento Ñ", "Empty amount note", "main > h1", "Pay button", "tab"]
        expect(rows).to_have_text(names)
        box = p.get_by_label("Filter elements")
        for text, expected in (
            ("PAY", ["Pay button", "tab"]),
            ("descuento ñ", ["Descuento Ñ"]),
            ("#empty", ["Empty amount note"]),
            ("  h1 ", ["main > h1"]),
            ("missing", []),
            ("", names),
        ):
            with self.subTest(text=text):
                box.fill(text)
                expect(rows).to_have_text(expected)
                expect(p.locator(".found .empty")).to_have_count(0 if expected else 1)
        expect(p.locator(".grp")).to_have_text(["Whole page", "In #Panel-Payment · not shown now"])
        pending = p.get_by_role("button", name="Only pending")
        pending.click()
        expect(pending).to_have_attribute("aria-pressed", "true")
        expect(rows).to_have_text(["Descuento Ñ", "main > h1", "tab"])
        box.fill("#")
        expect(rows).to_have_text(["Descuento Ñ", "tab"])
        # The filter only affects the list: the page keeps its marks, and nothing counts as an edit.
        expect(p.get_by_role("button", name="Edit Pay button", exact=True)).to_be_visible()
        expect(p.locator("[data-act=save]")).to_be_disabled()
        # It stays after the visit to an element and when the panel is written again.
        rows.first.click()
        p.click("[data-t=chat]")
        p.click("[data-act=del-chat]")
        p.click(".eh [data-act=list]")
        expect(box).to_have_value("#")
        expect(rows).to_have_text(["tab"])
        box.focus()
        p.keyboard.press("End")
        p.evaluate("document.querySelector('#amount').click()")
        p.wait_for_timeout(100)
        p.keyboard.type("panel")
        expect(box).to_have_value("#panel")
        expect(rows).to_have_text(["tab"])
        # A scope without elements has nothing to filter.
        self.save(p)
        self.project_file.unlink()
        self.reload(p)
        p.click("#uispec-project")
        expect(p.locator(".body")).to_contain_text("The project has no elements")
        expect(box).to_have_count(0)

    def test_new_controls_with_the_same_data_id_get_separate_keys_across_views(self):
        p = self.open("/")
        p.evaluate("""() => {
            for (const id of ['one', 'two', 'three']) {
                const panel = document.createElement('section');
                panel.id = id;
                panel.style.paddingBlock = '40px';
                panel.setAttribute('role', 'tabpanel');
                panel.innerHTML = '<button data-ui-id="confirm">Confirm</button>';
                document.body.prepend(panel);
            }
        }""")
        for name in ("one", "two", "three"):
            self.inspect(p, f"#{name} button")
            p.fill("[data-f=description]", name)
        self.save(p, "Saved in this browser")
        items = p.evaluate("Object.values(UISpec.data.elements)")
        self.assertEqual(
            {it["view"]: it["description"] for it in items}, {"#one": "one", "#two": "two", "#three": "three"}
        )

    def test_project_mark_keeps_keyboard_focus_across_redraw(self):
        p = self.open()
        p.click("#uispec-project")
        label = p.get_by_role("button", name="Edit Total", exact=True)
        label.focus()
        p.evaluate("""() => new Promise(resolve => {
            dispatchEvent(new Event('scroll'));
            requestAnimationFrame(() => resolve());
        })""")
        expect(label).to_be_focused()
        p.keyboard.press("Enter")
        expect(p.locator(".es")).to_have_text("#total")
        p.fill("[data-f=description]", "Shared amount")
        self.assertEqual(p.evaluate("UISpec.project.elements.total.description"), "Shared amount")
        self.assertFalse(p.evaluate("'total' in UISpec.data.elements"))

    def test_touch_mark_opens_editor_and_respects_reference_picking(self):
        p = self.open(viewport=PHONE, has_touch=True)
        p.evaluate("""() => {
            document.querySelector('#pay').style.cssText = 'position:fixed;top:170px;left:30px';
        }""")
        p.tap("[data-act=inspect]")
        label = p.get_by_role("button", name="Edit Pay button", exact=True)
        label.tap()
        expect(p.locator(".panel")).to_be_visible()
        expect(p.locator(".banner")).to_be_hidden()
        expect(p.locator(".es")).to_have_text("#pay")
        p.tap("[data-t=rules]")
        p.tap("[data-act=pick]")
        label.tap()
        expect(p.locator("[data-b=rules]")).to_have_value("`#pay` ")

    def test_existing_fields_and_entries_edit_in_place_and_survive_reload(self):
        path = self.page_file
        expected = read_spec(path)
        item = expected["elements"]["pay"]
        description, mobile_before = item["description"], item["devices"]["mobile"]
        item["chat"] = ["First task", "Second task"]
        write_spec(path, expected)
        p = self.open()
        p.click("[data-k=pay]")
        self.assertEqual(p.get_by_role("button", name="Edit description").count(), 1)
        p.get_by_role("button", name="Edit description").click()
        box = p.locator("[data-f=description]")
        expect(box).to_be_focused()
        expect(box).to_have_value(item["description"])
        item["description"] = "Review before sending"
        box.fill(item["description"])
        p.click("[data-t=devices]")
        p.get_by_role("button", name="Edit Mobile").click()
        mobile = p.get_by_role("textbox", name="Mobile")
        expect(mobile).to_be_focused()
        expect(mobile).to_have_value(item["devices"]["mobile"])
        item["devices"]["mobile"] = "Below the amount"
        mobile.fill(item["devices"]["mobile"])
        p.click("[data-t=rules]")
        p.get_by_role("button", name="Edit rule 2").click()
        box = p.locator("[data-b=rules]")
        expect(box).to_have_value(item["rules"][1])
        item["rules"][1] = "Desactiva el botón si el descuento supera el 5 %."
        box.fill(item["rules"][1])
        p.click("[data-act=apply-entry]")
        expect(p.locator(".rules .entry > span")).to_have_text(item["rules"])
        p.click("[data-t=chat]")
        p.get_by_role("button", name="Edit task 1").click()
        expect(p.locator("[data-b=chat]")).to_have_value("First task")
        item["chat"][0] = 'Replace <copy> & "quotes"'
        p.fill("[data-b=chat]", item["chat"][0])
        p.click("[data-act=apply-entry]")
        self.save(p)
        item["before"] = {"description": description, "devices": {"mobile": mobile_before}}
        self.assertEqual(read_spec(path), expected)
        expect(p.locator(".changes summary")).to_have_text("Pending changes (2)")
        expect(p.locator('.fab-n [title="Pending tasks"]')).to_have_text("4")
        expect(p.locator("[data-act=save]")).to_be_disabled()
        p.reload()
        p.evaluate("UISpec.ready")
        self.assertEqual(p.evaluate("UISpec.data"), expected)
        self.assertIn(item["chat"][0], p.evaluate("UISpec.prompt()"))

    def test_cosmetic_edits_save_the_wording_without_requests(self):
        path = self.page_file
        doc = read_spec(path)
        item = doc["elements"]["pay"]
        item["description"] = "Open the café"
        write_spec(path, doc)
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=label]", "New human name")
        p.fill("[data-f=description]", "  OPEN   the\ncafe\u0301  ")
        p.click("[data-t=devices]")
        p.fill('[data-f="devices.mobile"]', " full    WIDTH below the TOTAL  ")
        p.click("[data-act=edit-widths]")
        p.click("[data-act=apply-widths]")
        self.save(p)
        saved = read_spec(path)["elements"]["pay"]
        self.assertEqual(saved["description"], "OPEN   the\ncafe\u0301")
        self.assertEqual(saved["devices"]["mobile"], "full    WIDTH below the TOTAL")
        self.assertNotIn("before", saved)
        self.assertNotIn("before:", path.read_text())
        self.assertNotIn("after:", path.read_text())
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))
        expect(p.locator(".changes")).to_have_count(0)

    def test_multiple_saves_compact_changes_and_undo_across_reload(self):
        path = self.page_file
        p = self.open()
        original = p.evaluate("UISpec.data.elements.pay")
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "A first edit")
        p.click("[data-t=devices]")
        p.click("[data-act=del-dev][data-d=mobile]")
        p.click("[data-act=add-dev][data-d=tablet]")
        p.fill('[data-f="devices.tablet"]', "Centered")
        p.click("[data-t=rules]")
        p.click("[data-act=del-rule][data-i='0']")
        p.fill("[data-b=rules]", "disable if value(amount) is 0")
        p.click("[data-act=add-rules]")
        self.save(p)
        p.reload()
        p.evaluate("UISpec.open(); UISpec.ready")
        expect(p.locator("[data-k=pay] .w")).to_have_text("3 pending")
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "A second edit")
        preview = p.evaluate("UISpec.prompt('pay')")
        self.assertIn("A second edit", preview)
        self.assertNotIn("A first edit", preview)
        p.click("[data-t=rules]")
        p.get_by_role("button", name="Edit rule 2").click()
        p.fill("[data-b=rules]", "show if value(amount) is greater than 0")
        p.click("[data-act=apply-entry]")
        self.save(p)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        saved = read_spec(path)["elements"]["pay"]
        self.assertEqual(
            saved["before"],
            {
                "description": original["description"],
                "devices": {"mobile": original["devices"]["mobile"], "tablet": None},
            },
        )
        self.assertEqual(saved["description"], "A second edit")
        self.assertEqual(saved["devices"]["tablet"], "Centered")
        self.assertNotIn("mobile", saved["devices"])
        self.assertNotIn("changes:", path.read_text())
        self.assertNotIn("after:", path.read_text())
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()"))["elements"]["pay"], saved)
        for prompt in ("UISpec.prompt()", "UISpec.prompt('pay')"):
            self.assertEqual(p.evaluate(prompt).count("- [ ] Apply "), 3)
        p.click("[data-t=description]")
        p.fill("[data-f=description]", original["description"].upper())
        p.click("[data-t=devices]")
        p.click("[data-act=del-dev][data-d=tablet]")
        p.click("[data-act=add-dev][data-d=mobile]")
        p.fill('[data-f="devices.mobile"]', original["devices"]["mobile"])
        p.click("[data-t=rules]")
        p.get_by_role("button", name="Edit rule 2").click()
        p.fill("[data-b=rules]", original["rules"][0])
        p.click("[data-act=apply-entry]")
        self.save(p)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertNotIn("before", read_spec(path)["elements"]["pay"])
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))

    def test_unicode_and_escaped_ids_stay_literal_when_comparing_prose(self):
        pairs = [
            ("#Árbol", "#árbol"),
            ("#Menú", "#MenÚ"),
            ("#Cafe\u0301", "#Café"),
            (r"#Pay\.Now", r"#Pay\.now"),
            (r"#\31 2Pay", r"#\31 2pay"),
            (r"#Pay\ Now", r"#Pay\ now"),
        ]
        data = read_spec(self.page_file)
        item = data["elements"]["pay"]
        item["description"] = f"Open {pairs[0][0]} here"
        item["devices"] = {
            device: f"Open {old} here" for device, (old, _) in zip(ui.DEVICE_KEYS, pairs[1:], strict=True)
        }
        write_spec(self.page_file, data)
        p = self.open()

        def edit(index):
            p.click("[data-k=pay]")
            p.fill("[data-f=description]", f"OPEN   {pairs[0][index]} HERE")
            p.click("[data-t=devices]")
            for device, pair in zip(ui.DEVICE_KEYS, pairs[1:], strict=True):
                p.fill(f'[data-f="devices.{device}"]', f"OPEN   {pair[index]} HERE")
            self.save(p)
            return read_spec(self.page_file)["elements"]["pay"]

        changed = edit(1)
        self.assertEqual(changed.get("before"), {"description": item["description"], "devices": item["devices"]})
        self.reload(p)
        self.assertNotIn("before", edit(0))
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt('pay')"))

    def test_pending_values_follow_typing_without_replacing_the_editor(self):
        doc = read_spec(self.page_file)
        item = doc["elements"]["pay"]
        item["before"] = {"description": "Original", "devices": {"mobile": "Old width"}}
        write_spec(self.page_file, doc)
        p = self.open()
        p.click("[data-k=pay]")
        p.click(".changes summary")
        changes = p.locator(".changes")
        description = p.locator("[data-f=description]")
        self.count_snapshots(p)
        description.fill("  Confirm <once>  ")
        self.assertIn("Current · Confirm <once>", changes.inner_text())
        self.assertIn("Before · Original", changes.inner_text())
        expect(description).to_be_focused()
        self.assertEqual(p.evaluate("snapshots"), 0)
        p.click("[data-t=devices]")
        self.assertIn("Current · Confirm <once>", changes.inner_text())
        mobile = p.locator('[data-f="devices.mobile"]')
        mobile.fill("Inline")
        self.assertIn("Current · Inline", changes.inner_text())
        mobile.fill("  ")
        self.assertIn("Current · (unset)", changes.inner_text())
        expect(mobile).to_be_focused()
        self.assertEqual(read_spec(self.page_file), doc)
        self.save(p)
        saved = read_spec(self.page_file)["elements"]["pay"]
        self.assertEqual(saved["description"], "Confirm <once>")
        self.assertNotIn("mobile", saved["devices"])
        self.assertEqual(saved["before"], item["before"])

    def test_case_sensitive_literals_and_partial_verification(self):
        path = self.page_file
        doc = read_spec(path)
        item = doc["elements"]["pay"]
        item["description"] = "Open `#Order`"
        item["devices"]["mobile"] = "Open below `#Menu`"
        write_spec(path, doc)
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "Open `#order`")
        p.click("[data-t=devices]")
        p.fill('[data-f="devices.mobile"]', "Open below `#menu`")
        self.save(p)
        expect(p.locator(".changes summary")).to_have_text("Pending changes (2)")
        p.click(".changes summary")
        expect(p.locator(".changes")).to_contain_text("Open `#Order`")
        p.get_by_role("button", name="Mark description as verified").click()
        self.save(p)
        saved = read_spec(path)
        result = saved["elements"]["pay"]
        self.assertEqual(result["description"], "Open `#order`")
        self.assertEqual(result["before"], {"devices": {"mobile": "Open below `#Menu`"}})
        del result["before"]
        write_spec(path, saved)
        self.reload(p)
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))

    def test_entry_edits_protect_original_and_separate_unsent_drafts(self):
        p = self.open(viewport=PHONE, has_touch=True)
        p.tap("[data-k=pay]")
        p.tap("[data-t=rules]")
        original = p.evaluate("UISpec.data")
        p.fill("[data-b=rules]", "Draft for a new rule")
        p.get_by_role("button", name="Edit rule 1").tap()
        p.fill("[data-b=rules]", "   ")
        expect(p.locator("[data-act=apply-entry]")).to_be_disabled()
        p.fill("[data-b=rules]", "hide if")
        p.tap("[data-act=pick]")
        p.tap("#amount")
        expect(p.locator("[data-b=rules]")).to_have_value("hide if `#amount` ")
        p.tap("[data-t=description]")
        p.tap("[data-act=save]")
        expect(p.locator(".stt")).to_contain_text("Apply or cancel")
        self.assertEqual(p.evaluate("UISpec.data"), original)
        p.tap("[data-t=rules]")
        expect(p.locator("[data-b=rules]")).to_have_value("hide if `#amount` ")
        p.tap("[data-act=cancel-entry]")
        expect(p.locator("[data-b=rules]")).to_have_value("Draft for a new rule")
        self.assertEqual(p.evaluate("UISpec.data"), original)

    def test_move_panel_uncovers_target_and_keeps_drafts(self):
        p = self.open(viewport={"width": 1440, "height": 900})
        p.evaluate("""() => {
            const button = document.createElement('button');
            button.id = 'behind';
            button.textContent = 'Covered action';
            button.style.cssText = 'position:fixed;right:20px;top:50%;height:44px';
            button.onclick = () => window.activated = true;
            document.body.append(button);
        }""")
        hit = "document.elementFromPoint(innerWidth - 40, innerHeight / 2 + 20).id"
        self.assertEqual(p.evaluate(hit), "uispec-host")
        p.click("[data-act=inspect]")
        instructions = p.locator(".banner .bt")
        self.assertTrue(
            instructions.evaluate("""text => {
            const box = text.getBoundingClientRect();
            const target = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
            return target.id !== 'uispec-host';
        }""")
        )
        move = p.locator("[data-act=move-panel]")
        expect(move).to_have_accessible_name("Move left")
        move.press("Enter")
        expect(move).to_be_focused()
        expect(move).to_have_accessible_name("Move right")
        self.assertEqual(p.evaluate(hit), "behind")
        p.click("#behind")
        self.assertFalse(p.evaluate("!!window.activated"))
        expect(p.locator(".es")).to_have_text("#behind")
        p.click("[data-t=chat]")
        draft = p.locator("[data-b=chat]")
        draft.fill("Keep this draft")
        move.click()
        self.assertEqual(p.evaluate(hit), "uispec-host")
        expect(draft).to_have_value("Keep this draft")
        expect(p.locator(".fab-n .u")).to_have_count(1)

    def test_ancestor_id_does_not_make_a_positional_selector_stable(self):
        p = self.open()
        p.evaluate("""() => {
            const panel = document.createElement('section');
            panel.id = 'summary';
            panel.setAttribute('role', 'tabpanel');
            panel.innerHTML = '<div>Files</div><div>Inputs</div>' +
                '<div data-ui-id="size">Size</div><div id="12.files">List</div>';
            document.body.prepend(panel);
        }""")
        selector = "#summary > div:nth-of-type(2)"
        self.inspect(p, selector)
        expect(p.locator(".es")).to_contain_text(selector)
        expect(p.locator(".warn")).to_contain_text("no stable identifier")
        p.click("[data-t=chat]")
        p.fill("[data-b=chat]", "Hide when empty")
        p.click("[data-act=add-chat]")
        prompt = p.evaluate("UISpec.prompt()")
        self.assertEqual(prompt.count(selector), 1)
        self.assertIn("View: `#summary`", prompt)
        self.assertIn("- [ ] Hide when empty", prompt)
        for target in ("[data-ui-id=size]", '[id="12.files"]', "#pay"):
            self.inspect(p, target)
            expect(p.locator(".warn")).to_have_count(0)

    def test_panel_position_follows_viewport_and_survives_navigation(self):
        p = self.open(viewport={"width": 820, "height": 900})
        panel = p.locator(".panel")
        move = p.locator("[data-act=move-panel]")
        before = p.evaluate("[UISpec.data, UISpec.project]")
        move.click()
        self.assertEqual(panel.bounding_box()["x"], 0)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(p.evaluate("[UISpec.data, UISpec.project]"), before)
        p.evaluate("UISpec.close()")
        self.assertLess(p.locator(".fab").bounding_box()["x"], 50)
        p.goto(self.base + "/tabs.html")
        p.evaluate("UISpec.open(); UISpec.ready")
        self.assertEqual(panel.bounding_box()["x"], 0)
        p.set_viewport_size(PHONE)
        expect(move).to_have_accessible_name("Move down")
        self.assertEqual(panel.bounding_box()["y"], 0)
        p.evaluate("UISpec.close()")
        self.assertLess(p.locator(".fab").bounding_box()["y"], 50)
        p.click(".fab")
        move.click()
        expect(move).to_have_accessible_name("Move up")
        self.assertGreater(panel.bounding_box()["y"], 300)

    def test_arrows_walk_the_page_while_selecting(self):
        p = self.open()
        p.evaluate("""() => {
            window.keys = [];
            addEventListener('keydown', e => keys.push(e.key));
            const cover = document.createElement('div');
            cover.id = 'cover';
            cover.style.cssText = 'position:absolute;inset:0;z-index:9';
            document.getElementById('checkout').style.position = 'relative';
            document.getElementById('checkout').append(cover);
        }""")
        tag = p.locator(".hl-tag")
        p.click("[data-act=inspect]")
        # The cover receives the pointer in place of the controls below it.
        p.hover("#pay", force=True)
        for key, target in (
            ("ArrowRight", "div#cover"),
            ("ArrowDown", "div#cover"),
            ("ArrowLeft", "button#pay"),
            # The hidden note between both stays out.
            ("ArrowLeft", "p"),
            ("ArrowDown", "output#total"),
            ("ArrowRight", "output#total"),
            ("ArrowUp", "p"),
            ("ArrowUp", "form#checkout"),
            ("ArrowDown", "label"),
            ("ArrowDown", "input#amount"),
            ("ArrowUp", "label"),
            ("ArrowUp", "form#checkout"),
            ("ArrowRight", "nav"),
            # Only scripts and the inspector follow.
            ("ArrowRight", "nav"),
            ("ArrowUp", "body"),
            ("ArrowUp", "body"),
            ("ArrowLeft", "body"),
            ("ArrowDown", "h1"),
            ("ArrowRight", "p"),
            ("ArrowRight", "form#checkout"),
            ("ArrowDown", "label"),
            ("ArrowRight", "label"),
            ("ArrowDown", "input#discount"),
        ):
            p.keyboard.press(key)
            self.assertEqual(tag.text_content().split(" · ")[0], target, key)
        self.assertEqual(p.evaluate("window.keys"), [])
        p.keyboard.press("Control+ArrowLeft")
        self.assertEqual(p.evaluate("window.keys"), ["Control", "ArrowLeft"])
        p.keyboard.press("Enter")
        expect(p.locator(".es")).to_have_text("#discount")

    def test_arrows_follow_the_form_even_when_field_names_hide_its_properties(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <section id="section" style="padding-top:80px">
                <form id="signup">
                    <input id="email">
                    <input name="firstElementChild">
                    <input name="nextElementSibling">
                </form>
                <p id="after">After the form</p>
            </section>
            <input form="signup" name="parentElement">`)""")
        p.click("[data-act=inspect]")
        p.hover("#email")
        for key, target in (
            ("ArrowUp", "form#signup"),
            ("ArrowDown", "input#email"),
            ("ArrowUp", "form#signup"),
            ("ArrowRight", "p#after"),
            ("ArrowLeft", "form#signup"),
            ("ArrowUp", "section#section"),
        ):
            p.keyboard.press(key)
            self.assertEqual(p.locator(".hl-tag").text_content().split(" · ")[0], target, key)

    def test_arrows_go_through_a_wrapper_without_a_box(self):
        p = self.open()
        p.evaluate("""() => {
            const [wrapper, inner] = ['app', 'inner'].map(id => {
                const el = document.createElement('div');
                el.id = id;
                el.style.display = 'contents';
                return el;
            });
            const main = document.createElement('main');
            main.textContent = 'Content';
            wrapper.append(inner);
            inner.append(main);
            document.body.prepend(wrapper);
        }""")
        tag = p.locator(".hl-tag")
        p.click("[data-act=inspect]")
        p.hover("h1", position={"x": 5, "y": 5})
        for key, target in (
            ("ArrowLeft", "div#app"),
            ("ArrowDown", "div#inner"),
            ("ArrowDown", "main"),
            ("ArrowUp", "div#inner"),
            ("ArrowUp", "div#app"),
            ("ArrowUp", "body"),
            ("ArrowDown", "div#app"),
            ("ArrowRight", "h1"),
        ):
            p.keyboard.press(key)
            self.assertEqual(tag.text_content().split(" · ")[0], target, key)
            if target in {"div#app", "div#inner"}:
                self.assertEqual(p.locator(".hl").bounding_box(), p.locator("main").bounding_box())
                expect(tag).to_be_in_viewport()

    def test_arrows_skip_a_wrapper_that_shows_nothing(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="first">First</div>
            <div style="display:contents"> </div>
            <div style="display:contents"><div style="display:contents"><dialog>Closed</dialog></div></div>
            <div style="display:contents;visibility:hidden">Hidden</div>
            <form id="form" style="display:contents"><input name="firstElementChild"></form>
            <details>
                <summary id="summary">Summary</summary>
                <div style="display:contents"><p>Closed</p></div>
            </details>`)""")
        p.click("[data-act=inspect]")
        # Nothing that shows follows the summary, so the arrow stays there.
        for start, target in (("#first", "form#form"), ("#summary", "summary#summary")):
            with self.subTest(start=start):
                p.hover(start, position={"x": 5, "y": 5})
                p.keyboard.press("ArrowRight")
                self.assertEqual(p.locator(".hl-tag").text_content().split(" · ")[0], target)

    def test_arrows_reach_what_the_pointer_reaches_without_seeing_it(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="first">First</div>
            <section id="faded" style="opacity:0">Appears on scroll</section>
            <div style="visibility:hidden"><p>Hidden</p></div>
            <div id="hidden" style="visibility:hidden"><p id="shown" style="visibility:visible">Shown</p></div>
            <div id="last">Last</div>`)""")
        tag = p.locator(".hl-tag")
        p.click("[data-act=inspect]")
        for target in ("#faded", "#shown"):
            p.hover(target, position={"x": 5, "y": 5})
            expect(tag).to_contain_text(target)
        p.hover("#first", position={"x": 5, "y": 5})
        for key, target in (
            ("ArrowRight", "section#faded"),
            ("ArrowRight", "div#hidden"),
            ("ArrowDown", "p#shown"),
            ("ArrowUp", "div#hidden"),
            ("ArrowRight", "div#last"),
        ):
            p.keyboard.press(key)
            self.assertEqual(tag.text_content().split(" · ")[0], target, key)

    def test_arrows_reveal_an_offscreen_wrapper_without_a_box(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="start" style="margin-bottom:2000px">Start</div>
            <div id="wrapper" style="display:contents"><div style="display:contents">
                <div style="height:80px">Wrapped</div>
            </div></div>
            <div style="height:40px;overflow:auto">
                <div id="row" style="height:40px">Row</div>
                <span id="text" style="display:contents">Text only</span>
            </div>`)""")
        p.click("[data-act=inspect]")
        for start, target in (("#start", "div#wrapper"), ("#row", "span#text")):
            with self.subTest(target=target):
                p.hover(start, position={"x": 5, "y": 5})
                p.keyboard.press("ArrowRight")
                expect(p.locator(".hl-tag")).to_contain_text(target)
                expect(p.locator(".hl")).to_be_in_viewport(ratio=1)
        self.assertGreater(p.evaluate("row.parentElement.scrollTop"), 0)

    def test_arrows_show_the_closest_side_of_a_wrapper_that_does_not_fit(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="first" style="margin-bottom:2000px">First</div>
            <div id="wrapper"><div style="height:3000px">Tall</div></div>
            <div id="last" style="margin-top:2000px">Last</div>`)""")
        p.click("[data-act=inspect]")
        # The browser scrolls to an element with a box, and a wrapper without one has to end in the same place.
        for start, key in (("#first", "ArrowRight"), ("#last", "ArrowLeft")):
            positions = []
            for display in ("block", "contents"):
                p.evaluate("display => { wrapper.style.display = display; }", display)
                p.hover(start, position={"x": 5, "y": 5})
                p.keyboard.press(key)
                expect(p.locator(".hl-tag")).to_contain_text("div#wrapper")
                positions.append(p.evaluate("scrollY"))
            with self.subTest(key=key):
                self.assertEqual(*positions)

    def test_arrows_move_only_what_hides_the_element_despite_smooth_scrolling(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="box" style="height:100px;overflow:auto;scroll-behavior:smooth">
                <div id="first" style="height:2000px">First</div>
                <div id="next"><div style="height:50px">Next</div></div>
            </div>
            <div style="height:3000px"></div>`)""")
        p.click("[data-act=inspect]")
        for display in ("block", "contents"):
            with self.subTest(display=display):
                p.evaluate(
                    """display => {
                        next.style.display = display;
                        box.scrollTo({ top: 0, behavior: 'instant' });
                    }""",
                    display,
                )
                p.hover("#first", position={"x": 5, "y": 5})
                p.keyboard.press("ArrowRight")
                expect(p.locator(".hl-tag")).to_contain_text("div#next")
                expect(p.locator("#next > div")).to_be_in_viewport(ratio=1)
                self.assertEqual(p.evaluate("scrollY"), 0)

    def test_arrows_keep_their_rules_in_every_layout(self):
        """A new layout only has to join LAYOUTS: the rules stand for the expected target of each key."""
        p = self.open()
        p.evaluate(
            """html => {
                document.body.style.overflowX = 'hidden';
                document.body.insertAdjacentHTML('afterbegin', html);
            }""",
            LAYOUTS,
        )
        # The browser says what the pointer reaches, without the inspector in between.
        pointer = set(
            p.evaluate("""() => {
                const host = document.getElementById('uispec-host');
                const elements = [...layouts.querySelectorAll('[id]')];
                host.style.display = 'none';
                const reached = elements.filter(el => {
                    el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
                    const { left, top, width, height } = el.getBoundingClientRect();
                    return [[3, 3], [width / 2, height / 2]].some(
                        ([x, y]) => document.elementFromPoint(left + x, top + y) === el
                    );
                });
                host.style.display = '';
                for (const el of [document.scrollingElement, ...elements])
                    el.scrollTo({ left: 0, top: 0, behavior: 'instant' });
                return reached.map(el => el.id);
            }""")
        )
        self.assertLessEqual({"faded", "shown", "off", "cover", "menu", "next-slide", "last-row", "tall-box"}, pointer)

        def press(key):
            p.keyboard.press(key)
            return p.evaluate("""() => {
                const mark = document.getElementById('uispec-host').shadowRoot.querySelector('.hl');
                const { left, right, top } = mark.getBoundingClientRect();
                const [name, size] = mark.textContent.split(' · ');
                const [width, height] = size.split(/[^0-9]/);
                const inView = top >= -1 && top < innerHeight && right > 0 && left < innerWidth;
                return [name.split('#')[1], +width + +height > 0 && inView];
            }""")

        seen = ["start"]

        def visit(target, outlined):
            self.assertNotIn(target, seen)
            seen.append(target)
            with self.subTest(target=target):
                self.assertTrue(outlined, "the outline has to start in view")

        def walk(here):
            while True:
                child, outlined = press("ArrowDown")
                if child != here:
                    visit(child, outlined)
                    walk(child)
                    self.assertEqual(press("ArrowUp")[0], here)
                following, outlined = press("ArrowRight")
                if following == here:
                    return
                visit(following, outlined)
                self.assertEqual(press("ArrowLeft")[0], here)
                self.assertEqual(press("ArrowRight")[0], following)
                here = following

        p.click("[data-act=inspect]")
        p.hover("#start", position={"x": 5, "y": 5})
        walk("start")
        self.assertEqual(seen[-1], "end")
        self.assertEqual(pointer - set(seen), set(), "the arrows have to reach what the pointer does")
        self.assertEqual([target for target in seen if target.startswith("no-")], [])
        p.keyboard.press("Escape")
        self.assertEqual(p.evaluate("[scrollX, slides.scrollLeft]"), [0, 0])

    def test_arrows_put_back_what_the_user_cannot_scroll(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="first">First</div>
            <nav id="menu" style="position:absolute;right:-300px;width:300px;height:50px">Menu</nav>
            <div id="slides" style="display:flex;overflow:hidden;width:200px">
                <div id="one" style="flex:none;width:200px">One</div>
                <div id="two" style="flex:none;width:200px">Two</div>
            </div>
            <div id="list" style="height:40px;overflow:auto">
                <div id="top" style="height:40px">Top</div>
                <div id="bottom" style="height:40px">Bottom</div>
            </div>
            <div style="height:3000px"></div>`)""")
        position = "[scrollX, slides.scrollLeft, list.scrollTop]"
        for owner in ("body", "html"):
            p.evaluate(
                """owner => {
                    document.body.style.overflowX = document.documentElement.style.overflowX = '';
                    document.querySelector(owner).style.overflowX = 'hidden';
                    scrollTo(0, 10);
                }""",
                owner,
            )
            for start, target, during, after in (
                ("#first", "nav#menu", [300, 0, 0], [0, 0, 0]),
                ("#one", "div#two", [0, 200, 0], [0, 0, 0]),
                # The user can scroll this one back.
                ("#top", "div#bottom", [0, 0, 40], [0, 0, 40]),
            ):
                for key in ("Escape", "Enter"):
                    with self.subTest(owner=owner, target=target, key=key):
                        p.evaluate("list.scrollTop = 0")
                        p.click("[data-act=inspect]")
                        p.hover(start, position={"x": 5, "y": 5})
                        p.keyboard.press("ArrowRight")
                        expect(p.locator(".hl-tag")).to_contain_text(target)
                        self.assertEqual(p.evaluate(position), during)
                        p.keyboard.press(key)
                        self.assertEqual(p.evaluate(position), after)
                        self.assertEqual(p.evaluate("scrollY"), 10)

    def test_arrows_bring_the_next_element_into_view(self):
        p = self.open()
        p.evaluate("""() => {
            document.querySelector('h1').style.marginBottom = '3000px';
            document.querySelector('.hint').id = 'far';
        }""")
        p.click("[data-act=inspect]")
        p.hover("h1")
        p.keyboard.press("ArrowRight")
        expect(p.locator("#far")).to_be_in_viewport()
        expect(p.locator(".hl-tag")).to_contain_text("p#far")
        # Nothing moves for a parent that is partly in view.
        before = p.evaluate("scrollY")
        self.assertGreater(before, 0)
        p.keyboard.press("ArrowUp")
        expect(p.locator(".hl-tag")).to_contain_text("body")
        self.assertEqual(p.evaluate("scrollY"), before)

    def test_arrows_scroll_the_container_of_the_next_element(self):
        p = self.open()
        p.evaluate("""() => {
            const box = document.createElement('div');
            box.id = 'box';
            box.style.cssText = 'height:80px;width:200px;overflow:auto';
            for (const id of ['first', 'middle', 'last']) {
                const row = document.createElement('div');
                row.id = id;
                row.textContent = id;
                row.style.height = id === 'middle' ? '150px' : '20px';
                box.append(row);
            }
            document.body.prepend(box);
        }""")
        p.click("[data-act=inspect]")
        p.hover("#first", position={"x": 5, "y": 5})
        p.keyboard.press("ArrowRight")
        # A row that is partly in view stays where it is.
        expect(p.locator(".hl-tag")).to_contain_text("div#middle")
        self.assertEqual(p.evaluate("box.scrollTop"), 0)
        p.keyboard.press("ArrowRight")
        expect(p.locator(".hl-tag")).to_contain_text("div#last")
        self.assertGreater(p.evaluate("box.scrollTop"), 0)
        self.assertEqual(p.evaluate("scrollY"), 0)
        box, row, mark = (p.locator(selector).bounding_box() for selector in ("#box", "#last", ".hl"))
        self.assertGreaterEqual(row["y"], box["y"])
        self.assertLessEqual(row["y"] + row["height"], box["y"] + box["height"])
        self.assertEqual(mark, row)

    def test_arrows_scroll_past_the_edge_of_the_visible_area(self):
        p = self.open()
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <div id="box" style="width:200px;height:80px">
                <div id="first" style="height:80px">First</div>
                <div id="last" style="height:30px">Last</div>
            </div>`)""")
        p.click("[data-act=inspect]")
        for overflow, border in (("auto", "1px solid"), ("hidden", "none"), ("visible", "none")):
            with self.subTest(overflow=overflow):
                p.evaluate(
                    """([overflow, border]) => {
                        Object.assign(box.style, {overflow, border});
                        box.scrollTop = 0;
                        scrollTo(0, 0);
                        if (overflow === 'visible')
                            first.style.height = (innerHeight - box.getBoundingClientRect().top) + 'px';
                    }""",
                    [overflow, border],
                )
                p.hover("#first", position={"x": 5, "y": 5})
                p.keyboard.press("ArrowRight")
                expect(p.locator(".hl-tag")).to_contain_text("div#last")
                expect(p.locator("#last")).to_be_in_viewport(ratio=1)

    def test_disabled_controls_can_be_selected(self):
        # Chromium sends no click to them nor to what they contain.
        for touch in (False, True):
            p = self.open(has_touch=touch)
            p.evaluate("""() => {
                document.querySelector('#discount').disabled = true;
                document.querySelector('#pay').disabled = true;
                document.querySelector('#pay').innerHTML = '<span id="pay-label">Pay</span>';
            }""")
            for target in ("#discount", "#pay-label"):
                with self.subTest(touch=touch, target=target):
                    p.click("[data-act=inspect]")
                    box = p.locator(target).bounding_box()
                    center = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                    (p.touchscreen.tap if touch else p.mouse.click)(*center)
                    expect(p.locator(".es")).to_have_text(target)
                    expect(p.locator(".banner")).to_be_hidden()

    def test_a_middle_click_does_not_open_a_link_while_selecting(self):
        p = self.open()
        p.evaluate("addEventListener('auxclick', e => { window.opened = !e.defaultPrevented; })")
        link = p.get_by_role("link", name="Tabs")
        p.click("[data-act=inspect]")
        link.click(button="middle")
        self.assertIsNone(p.evaluate("window.opened"))
        p.click("[data-act=cancel-mode]")
        link.click(button="middle")
        self.assertTrue(p.evaluate("window.opened"))

    def test_using_the_panel_does_not_disturb_the_open_dialog_of_the_page(self):
        for capture in (False, True):
            with self.subTest(capture=capture):
                self.use_the_panel_beside_a_dialog(capture)

    def use_the_panel_beside_a_dialog(self, capture):
        p = self.open()
        p.evaluate(
            """capture => {
            const on = (type, listener) => document.addEventListener(type, listener, {capture, passive: false});
            const dialog = document.createElement('div');
            dialog.id = 'coupon';
            dialog.role = 'dialog';
            dialog.tabIndex = -1;
            dialog.innerHTML = '<button id="redeem">Redeem</button>';
            document.querySelector('#checkout').prepend(dialog);
            on('click', e => { if (!dialog.contains(e.target)) dialog.hidden = true; });
            on('keydown', e => { if (e.key === 'Escape') dialog.hidden = true; });
            on('focusin', e => { if (!dialog.contains(e.target)) dialog.focus(); });
            for (const type of ['paste', 'wheel']) on(type, e => e.preventDefault());
        }""",
            capture,
        )
        dialog, field = p.locator("#coupon"), p.locator("[data-f=description]")
        p.click("[data-act=export]")
        p.click("[data-t=import]")
        p.fill(".mt", "line\n" * 200)
        p.evaluate("document.querySelector('#uispec-host').shadowRoot.querySelector('.mt').scrollTo(0, 0)")
        p.hover(".mt")
        p.mouse.wheel(0, 200)
        p.wait_for_function("document.querySelector('#uispec-host').shadowRoot.querySelector('.mt').scrollTop > 0")
        p.click("[data-act=mclose]")
        p.click("[data-act=inspect]")
        p.focus("#redeem")
        p.keyboard.press("Escape")
        expect(p.locator(".banner")).to_be_hidden()
        self.inspect(p, "#redeem")
        expect(p.locator(".es")).to_have_text("#redeem · in #coupon")
        field.click()
        p.keyboard.type("Copy ")
        p.keyboard.press("Control+a")
        p.keyboard.press("Control+c")
        p.keyboard.press("End")
        p.keyboard.press("Control+v")
        expect(field).to_have_value("Copy Copy ")
        p.keyboard.press("Escape")
        expect(dialog).to_be_visible()
        p.focus("#redeem")
        p.keyboard.press("Escape")
        expect(dialog).to_be_hidden()

    def test_a_read_that_ends_while_selecting_does_not_let_the_click_through(self):
        p = self.open()
        p.evaluate("""() => {
            UISpec.close();
            document.querySelector('#pay').addEventListener('click', () => { window.paid = true; });
        }""")
        held = self.hold_request(p, "toggle")
        p.click("[data-act=inspect]")
        held.continue_()
        p.evaluate("UISpec.ready")
        p.click("#pay")
        expect(p.locator(".es")).to_have_text("#pay")
        self.assertIsNone(p.evaluate("window.paid"))

    def test_a_menu_that_closes_without_the_focus_can_be_annotated(self):
        p = self.open()
        p.evaluate("""() => {
            UISpec.close();
            const menu = document.createElement('div');
            menu.id = 'menu';
            menu.innerHTML = '<button id="refund">Refund</button>';
            menu.addEventListener('focusout', e => { menu.hidden = !menu.contains(e.relatedTarget); });
            document.querySelector('#checkout').prepend(menu);
        }""")
        p.focus("#refund")
        p.click(".fab")
        # Reading the files again closes the export window.
        p.evaluate("UISpec.ready")
        p.click("[data-act=export]")
        p.click("[data-act=mclose]")
        self.inspect(p, "#refund")
        expect(p.locator(".es")).to_have_text("#refund")
        expect(p.locator("#menu")).to_be_visible()
        p.fill("[data-f=description]", "Ask first")
        expect(p.locator("#menu")).to_be_visible()
        p.focus("#refund")
        expect(p.locator("#menu")).to_be_visible()
        p.click("[data-f=description]")
        p.focus("#discount")
        expect(p.locator("#menu")).to_be_hidden()

    def test_a_dialog_that_keeps_the_focus_lets_the_panel_have_it(self):
        p = self.open()
        p.evaluate("""() => {
            const form = document.querySelector('#checkout');
            window.left = [];
            form.addEventListener('focusout', e => {
                left.push(e.target.id);
                if (e.relatedTarget && !form.contains(e.relatedTarget)) e.target.focus();
            });
            document.querySelector('#discount').addEventListener('blur', () => left.push('blur'));
        }""")
        p.focus("#discount")
        self.inspect(p, "#pay")
        p.click("[data-f=description]")
        p.keyboard.press("Control+a")
        p.keyboard.type("Send a receipt")
        expect(p.locator("[data-f=description]")).to_have_value("Send a receipt")
        self.assertEqual(p.evaluate("left"), [])
        p.focus("#pay")
        self.assertEqual(p.evaluate("left"), ["blur", "discount"])

    def test_a_modal_dialog_of_the_page_can_be_annotated(self):
        p = self.open()
        p.evaluate("""() => {
            for (const id of ['confirm', 'edit']) {
                const dialog = document.createElement('dialog');
                dialog.id = id;
                dialog.innerHTML = `<button id="${id}-ok">OK</button>`;
                // This style would move the panel with the dialog and clip it.
                dialog.style = 'left: 30%; top: 50%; margin: 0; overflow: auto; transform: translate(-50%, -50%)';
                document.body.append(dialog);
            }
        }""")
        place = p.locator(".panel").bounding_box()
        # The last one to open can come first in the document.
        for name in ("edit", "confirm"):
            with self.subTest(name):
                p.evaluate("id => document.getElementById(id).showModal()", name)
                expect(p.locator(f"#{name} > #uispec-host")).to_have_count(1)
                self.assertEqual(p.locator(".panel").bounding_box(), place)
                self.inspect(p, f"#{name}-ok")
                expect(p.locator(".es")).to_have_text(f"#{name}-ok · in #{name}")
                p.locator("[data-f=description]").press_sequentially(f"Close {name}")
                p.keyboard.press("Escape")
                expect(p.locator(f"#{name}")).to_have_js_property("open", True)
        p.evaluate("document.getElementById('confirm').close()")
        self.inspect(p, "#edit-ok")
        expect(p.locator("[data-f=description]")).to_have_value("Close edit")
        p.evaluate("document.getElementById('edit').close()")
        expect(p.locator("body > #uispec-host")).to_have_count(1)
        expect(p.locator("[data-f=description]")).to_have_value("Close edit")

    def test_a_modal_dialog_of_a_web_component_can_be_annotated(self):
        p = self.open()
        p.evaluate("""() => {
            const box = document.createElement('x-dialog');
            box.innerHTML = '<button id="agree">Agree</button>';
            document.body.append(box);
            // Libraries such as Material Web and Web Awesome nest components around the dialog.
            const inner = box.attachShadow({mode: 'open'}).appendChild(document.createElement('x-frame'));
            inner.innerHTML = '<slot></slot>';
            inner.attachShadow({mode: 'open'}).innerHTML =
                '<dialog><button class="close">Close</button><slot></slot></dialog>';
            window.dialog = inner.shadowRoot.firstChild;
            dialog.showModal();
        }""")
        expect(p.locator("dialog > #uispec-host")).to_have_count(1)
        self.inspect(p, "#agree")
        expect(p.locator(".es")).to_have_text("#agree")
        p.click("[data-f=description]")
        p.keyboard.type("Ask first")
        p.keyboard.press("Escape")
        self.assertTrue(p.evaluate("dialog.open"))
        self.inspect(p, ".close")
        expect(p.locator(".ek")).to_contain_text("x-dialog")
        p.evaluate("dialog.close()")
        expect(p.locator("body > #uispec-host")).to_have_count(1)
        self.save(p)

    def test_the_panel_works_when_the_page_blocks_everything_outside_its_dialog(self):
        p = self.open()
        p.evaluate("""() => {
            const pay = document.getElementById('pay');
            for (const element of document.body.children) element.inert = !element.contains(pay);
        }""")
        self.assertTrue(p.evaluate("document.getElementById('uispec-host').inert"))
        self.inspect(p, "#pay")
        expect(p.locator(".es")).to_contain_text("#pay")

    def test_saved_paths_do_not_count_the_inspector(self):
        p = self.open()
        p.evaluate("""() => {
            const toast = document.createElement('div');
            toast.className = 'toast';
            toast.style = 'position: fixed; left: 40px; bottom: 40px';
            toast.textContent = 'Saved';
            document.body.append(toast);
        }""")
        self.inspect(p, ".toast")
        selector = p.locator(".es").inner_text()
        p.evaluate("document.getElementById('uispec-host').remove()")
        expect(p.locator(selector)).to_have_class("toast")

    def test_inspector_returns_after_the_page_replaces_its_body(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "Send a receipt")
        p.evaluate("""() => {
            const next = document.createElement('body');
            next.innerHTML = '<button id="pay">Pay</button>';
            document.body.replaceWith(next);
        }""")
        expect(p.locator("[data-f=description]")).to_have_value("Send a receipt")
        self.save(p)
        expect(p.locator("#uispec-host")).to_have_count(1)

    def test_the_panel_works_where_the_page_requires_trusted_types(self):
        page = self.site / "with-script.html"
        policy = "require-trusted-types-for 'script'; trusted-types ui-spec"
        meta = f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">'
        page.write_text(page.read_text().replace("<head>", meta))
        p = self.open()
        # The page itself cannot write HTML.
        with self.assertRaisesRegex(Error, "TrustedHTML"):
            p.evaluate("document.body.innerHTML = '<p>'")
        self.inspect(p, "#pay")
        p.fill("[data-f=description]", "Send <b>a receipt</b>")
        self.save(p)
        for tab in ("rules", "devices", "chat"):
            p.click(f"[data-act=tab][data-t={tab}]")
        p.click("[data-act=export]")
        p.click("[data-act=mtab][data-t=import]")
        expect(p.locator("[data-act=imp-merge]")).to_be_visible()

    def test_the_panel_keeps_its_styles_under_the_documented_policy(self):
        page = self.site / "with-script.html"
        policy = f"default-src 'self'; script-src 'self' {self.api}; connect-src {self.api}"
        meta = f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">'
        page.write_text(page.read_text().replace("<head>", meta))
        p = self.open()
        expect(p.locator(".panel")).to_have_css("position", "fixed")
        expect(p.locator(".modal")).to_be_hidden()
        p.click("[data-act=inspect]")
        expect(p.locator("#amount")).to_have_css("cursor", "crosshair")

    def test_the_printed_page_omits_the_inspector(self):
        p = self.open()
        p.evaluate("""() => {
            const panel = document.querySelector('#uispec-host').shadowRoot.querySelector('.panel');
            addEventListener('beforeprint', () => { window.printed = panel.checkVisibility(); });
        }""")
        p.pdf()
        self.assertIs(p.evaluate("window.printed"), False)
        expect(p.locator(".panel")).to_be_visible()

    def test_can_move_touch_selection_instructions_off_a_control(self):
        p = self.open(viewport=PHONE, has_touch=True, is_mobile=True)
        p.evaluate("""() => {
            const field = document.getElementById('amount');
            field.style.cssText = 'position:fixed;top:16px;left:100px;width:160px;height:40px';
            field.onclick = () => window.activated = true;
        }""")
        p.tap("[data-act=move-panel]")
        p.tap("[data-k=pay]")
        p.tap("[data-t=rules]")
        p.tap("[data-act=pick]")
        expect(p.locator(".panel")).to_be_hidden()
        hit = "document.elementFromPoint(180, 36).id"
        self.assertEqual(p.evaluate(hit), "uispec-host")
        p.tap("[data-act=move-banner]")
        self.assertEqual(p.evaluate(hit), "amount")
        p.tap("#amount")
        expect(p.locator("[data-b=rules]")).to_have_value("`#amount` ")
        self.assertFalse(p.evaluate("!!window.activated"))
        self.assertEqual(p.locator(".panel").bounding_box()["y"], 0)

    def test_moving_panel_without_browser_storage(self):
        p = self.open()
        p.add_init_script("""Object.defineProperty(window, 'localStorage', {
            get() { throw new Error('Storage disabled'); }
        })""")
        errors = []
        p.on("pageerror", errors.append)
        p.reload()
        p.evaluate("UISpec.open(); UISpec.ready")
        p.click("[data-act=move-panel]")
        self.assertEqual(p.locator(".panel").bounding_box()["x"], 0)
        self.assertEqual(errors, [])

    def test_chat_can_queue_or_save_the_current_scope_in_one_click(self):
        p = self.open()
        self.inspect(p, "#amount")
        p.click("[data-t=chat]")
        original = self.page_file.read_bytes()
        project = self.project_file.read_bytes()
        p.fill("[data-b=chat]", "First request")
        p.click("[data-act=add-chat]")
        expect(p.locator(".stt")).to_contain_text("Press Save")
        self.assertEqual(self.page_file.read_bytes(), original)
        p.fill("[data-b=chat]", "Second request")
        p.click("[data-act=add-save-chat]")
        expect(p.locator(".stt")).to_contain_text("Saved to ui-spec/with-script_html.yaml")
        self.assertEqual(self.project_file.read_bytes(), project)
        self.reload(p)
        self.assertEqual(p.evaluate("UISpec.data.elements.amount.chat"), ["First request", "Second request"])

    def test_empty_tabs_have_named_fields_without_examples_or_hints(self):
        p = self.open()
        self.inspect(p, "#amount")
        for tab, name in (
            ("description", "Description"),
            ("devices", "Mobile"),
            ("rules", "New permanent rule"),
            ("chat", "New action starting from this element"),
        ):
            p.click(f"[data-t={tab}]")
            if tab == "devices":
                expect(p.locator(".panel .hint")).to_have_count(0)
                p.click("[data-act=add-dev][data-d=mobile]")
            expect(p.locator(".panel [placeholder], .panel .hint, #entry-hint")).to_have_count(0)
            expect(p.get_by_role("textbox", name=name, exact=True)).to_have_value("")

    def test_rules_are_permanent_and_chat_starts_at_the_selected_element(self):
        p = self.open()
        self.inspect(p, "#amount")
        p.click("[data-t=rules]")
        rule = "Mantén el formato monetario del usuario."
        p.fill("[data-b=rules]", rule)
        p.click("[data-act=add-rules]")
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["amount"], {"selector": "#amount", "rules": [rule]})
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))
        p.click("[data-t=chat]")
        example = "Añade un botón a la derecha para recalcular el importe"
        box = p.locator("[data-b=chat]")
        expect(box).to_have_accessible_name("New action starting from this element")
        expect(box).to_have_accessible_description("")
        expect(box).to_have_value("")
        self.assertNotIn(example, p.evaluate("UISpec.prompt('amount')"))
        box.fill(example)
        p.click("[data-act=add-chat]")
        self.save(p)
        self.reload(p)
        for expression in ("UISpec.prompt()", "UISpec.prompt('amount')"):
            prompt = p.evaluate(expression)
            self.assertIn("selected element as the starting point in the UI", prompt)
            self.assertIn("`#amount`", prompt)
            self.assertIn("- Permanent rule: " + rule, prompt)
            self.assertEqual(prompt.count("- [ ] "), 1)
            self.assertIn("- [ ] " + example, prompt)
        p.click("[data-k=amount]")
        p.click("[data-t=chat]")
        p.click("[data-act=del-chat]")
        self.save(p)
        self.reload(p)
        self.assertEqual(p.evaluate("UISpec.data.elements.amount"), {"selector": "#amount", "rules": [rule]})
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))

    def test_selection_does_not_read_or_display_a_password(self):
        p = self.open()
        p.evaluate("""() => {
            const field = document.createElement('input');
            field.id = 'secret';
            field.type = 'password';
            field.value = 'private-example';
            window.reads = 0;
            Object.defineProperty(field, 'value', {get() { ++window.reads; return 'private-example'; }});
            document.body.prepend(field);
        }""")
        self.inspect(p, "#secret")
        expect(p.locator(".es")).to_have_text("#secret")
        expect(p.locator(".ek")).not_to_contain_text("private-example")
        self.assertEqual(p.evaluate("window.reads"), 0)

    def test_old_syntax_is_inert_and_free_text_stays_in_rules(self):
        rules = ["hide if value(discount) is 0", "hide if bad", "Usa el color del tema"]
        seed = {"elements": {"pay": {"selector": "#pay", "rules": rules}}}
        p = self.open("/", config={"seed": seed})
        expect(p.locator("[data-act=verify], [data-act=probe], .fab-n .b")).to_have_count(0)
        self.assertFalse(p.evaluate("['check','probe','parseRule','summary'].some(k => k in UISpec)"))
        p.evaluate("""() => {
            window.reads = 0;
            Object.defineProperty(document.getElementById('discount'), 'value', {get() { ++reads; return '0'; }});
        }""")
        p.click("[data-k=pay]")
        p.click("[data-t=rules]")
        expect(p.locator(".rules .entry")).to_have_count(len(rules))
        self.assertEqual(p.evaluate("UISpec.data.elements"), seed["elements"])
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))
        self.assertEqual(p.evaluate("window.reads"), 0)

    def test_quoted_data_identifiers_survive_save_and_reload(self):
        p = self.open()
        key = 'total "EUR" \\ retail'
        p.evaluate(
            """key => {
            document.querySelector('h1').dataset.uiId = key;
            document.body.dataset.uiView = 'view ' + key;
        }""",
            key,
        )
        self.inspect(p, "h1")
        p.click("[data-t=rules]")
        p.fill("[data-b=rules]", "show if value(amount) is greater than 0")
        p.click("[data-act=add-rules]")
        self.save(p)
        self.reload(p)
        self.assertIn("show if value(amount) is greater than 0", p.evaluate("k => UISpec.prompt(k)", key))
        item = p.evaluate("k => UISpec.data.elements[k]", key)
        for field, tag in (("selector", "H1"), ("view", "BODY")):
            self.assertEqual(p.evaluate("s => document.querySelector(s).tagName", item[field]), tag)

    def test_exported_yaml_keeps_unicode_separators_in_the_route_on_one_comment_line(self):
        page = "/café\u2028menu\u2029today"
        p = self.open("/", config={"page": page}, panel=False)
        self.assertIsNone(p.evaluate("UISpec.error"))
        exported = p.evaluate("UISpec.yaml()")
        self.assertEqual(ui.parse_yaml(exported)["page"], page)
        self.assertEqual(exported.splitlines()[0], r"# UI Spec: /café\u2028menu\u2029today")

    def test_exported_yaml_keeps_text_that_yaml_cannot_hold_plainly(self):
        path = self.page_file
        data = read_spec(path)
        data["elements"]["pay"].update(
            description="tab\tinside",
            chat=[
                "nel\u0085",
                "separator\u2028line",
                "delete\u007f",
                "bell\u0007",
                "\ufffe",
            ],
        )
        # A YAML reader gives up on a simple key after 1,024 characters.
        data["elements"] |= {"k" * size: {"selector": "#pay", "rules": ["Keep it"]} for size in (1024, 1025)}
        write_spec(path, data)
        p = self.open()
        self.assertEqual(p.evaluate("UISpec.data"), data)
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()")), data)

    def test_exported_yaml_keeps_dates_and_digit_groups_as_text_for_yaml_1_1_readers(self):
        item = {"selector": "#pay", "label": "2026-12-30", "description": "1_000", "rules": ["1_000.5"]}
        p = self.open("/", panel=False, config={"seed": {"elements": {"pay": item}}})
        # The safe loader of PyYAML follows YAML 1.1, unlike the reader of the helper.
        self.assertEqual(ui.yaml.safe_load(p.evaluate("UISpec.yaml()"))["elements"]["pay"], item)

    def test_optional_description_rules_and_element_widths(self):
        path = self.page_file
        data = {
            "version": 1,
            "page": "/with-script.html",
            "elements": {"pay": {"selector": "#pay"}, "total": {"selector": "#total"}},
        }
        write_spec(path, data)
        p = self.open(viewport={"width": 980, "height": 800})
        self.assertEqual(p.evaluate("UISpec.data"), data)
        p.click("[data-k=pay]")
        expect(p.locator("[data-t=description]")).to_have_text("Description")
        expect(p.locator("[data-t=rules]")).to_have_text("Rules (0)")
        expect(p.locator(".dev")).to_contain_text("Tablet")
        p.click("[data-t=devices]")
        p.click("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "600")
        p.fill("[data-width=desktop]", "960")
        p.click("[data-act=apply-widths]")
        expect(p.locator(".dev")).to_contain_text("Desktop")
        data["elements"]["pay"]["breakpoints"] = {
            "tablet": 600,
            "desktop": 960,
        }
        self.assertEqual(p.evaluate("UISpec.data"), data)
        data["elements"]["pay"]["before"] = {"breakpoints": None}
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()")), data)
        self.assertIn("tablet 600–959px", p.evaluate("UISpec.prompt()"))
        self.save(p)
        self.assertEqual(read_spec(path), data)
        p.reload()
        p.evaluate("UISpec.open(); UISpec.ready")
        p.click("[data-k=total]")
        expect(p.locator(".dev")).to_contain_text("Tablet")
        p.click("[data-act=list]")
        p.click("[data-k=pay]")
        expect(p.locator(".dev")).to_contain_text("Desktop")
        p.click("[data-t=devices]")
        p.click("[data-act=reset-widths]")
        expect(p.locator(".dev")).to_contain_text("Tablet")
        del data["elements"]["pay"]["breakpoints"]
        del data["elements"]["pay"]["before"]
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()")), data)
        self.save(p)
        self.assertEqual(read_spec(path), data)

    def test_mixed_edits_finish_saving_and_keep_the_original_values(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.click("[data-t=devices]")
        p.fill('[data-f="devices.mobile"]', "New layout")
        self.save(p)
        p.click("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "660")
        p.click("[data-act=apply-widths]")
        p.click("[data-t=description]")
        p.fill("[data-f=description]", "New text")
        preview = p.evaluate("UISpec.prompt('pay')")
        self.save(p)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        item = read_spec(self.page_file)["elements"]["pay"]
        self.assertEqual(p.evaluate("UISpec.data.elements.pay"), item)
        self.assertIsNone(item["before"]["breakpoints"])
        self.assertIn("description", item["before"])
        self.assertEqual(item["before"]["devices"], {"mobile": "Full width below the total"})

        def panel_fields():
            return p.locator("[data-act=done-change]").evaluate_all("buttons => buttons.map(b => b.dataset.field)")

        fields = ["description", "breakpoints", "devices.mobile"]
        saved = p.evaluate("UISpec.prompt('pay')")
        self.assertEqual(panel_fields(), fields)
        for prompt in (preview, saved):
            tasks = [line for line in prompt.splitlines() if line.startswith("- [ ] Apply ")]
            self.assertEqual([line.split(":")[0] for line in tasks], [f"- [ ] Apply {field}" for field in fields])
        self.reload(p)
        p.click("[data-k=pay]")
        self.assertEqual(panel_fields(), fields)
        self.assertEqual(p.evaluate("UISpec.prompt('pay')"), saved)

    def test_before_preserves_original_widths_and_null_across_reload_and_cleanup(self):
        data = read_spec(self.page_file)
        old = {"tablet": 650, "desktop": 960}
        data["elements"]["pay"] = {"selector": "#pay", "breakpoints": old}
        write_spec(self.page_file, data)
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "New text")
        p.click("[data-t=devices]")
        p.click("[data-act=reset-widths]")
        self.save(p)
        self.reload(p)
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "Latest text")
        self.save(p)
        item = read_spec(self.page_file)["elements"]["pay"]
        self.assertEqual(item["before"], {"description": None, "breakpoints": old})
        self.assertNotIn("breakpoints", item)
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()"))["elements"]["pay"], item)
        self.assertIn('null → "Latest text"', p.evaluate("UISpec.prompt()"))
        p.click(".changes summary")
        expect(p.locator(".changes")).to_contain_text("tablet 650–959px")
        p.get_by_role("button", name="Mark breakpoints as verified").click()
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"]["before"], {"description": None})
        p.fill("[data-f=description]", "")
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"], {"selector": "#pay"})

    def test_invalid_breakpoint_draft_preserved_until_cancel(self):
        p = self.open()
        original = p.evaluate("UISpec.data")
        p.click("[data-k=pay]")
        p.click("[data-t=devices]")
        p.click("[data-act=edit-widths]")
        expect(p.locator("[data-width]")).to_have_count(2)
        expect(p.locator("[data-width=mobile]")).to_have_count(0)
        for value in ("", "-1", "0", "100.5", "1024"):
            p.fill("[data-width=tablet]", value)
            expect(p.locator("[data-act=apply-widths]")).to_be_disabled()
            expect(p.locator(".width-error")).to_be_visible()
        p.click("[data-t=description]")
        self.save(p, "Apply or cancel")
        p.click("[data-t=devices]")
        expect(p.locator("[data-width=tablet]")).to_have_value("1024")
        p.click("[data-act=cancel-widths]")
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(p.evaluate("UISpec.data"), original)

    def test_browser_documents_are_isolated_by_format_version(self):
        p = self.open("/")
        p.evaluate("""() => {
            localStorage.setItem('uispec:/', 'unrelated');
            localStorage.setItem('uispec:@global', 'unrelated');
        }""")
        p.reload()
        p.add_script_tag(path=str(ui.OVERLAY))
        p.evaluate("UISpec.open(); UISpec.ready")
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.inspect(p, "#pay")
        p.fill("[data-f=description]", "Confirm payment")
        self.save(p, "Saved in this browser")
        self.assertEqual(p.evaluate("JSON.parse(localStorage['uispec:v1:/']).version"), 1)
        self.assertEqual(p.evaluate("localStorage['uispec:/']"), "unrelated")
        self.assertEqual(p.evaluate("localStorage['uispec:@global']"), "unrelated")

    def test_mark_an_element_without_height_at_the_top_edge(self):
        p = self.open("/", config={"seed": {"elements": {"top": {"selector": "#top", "chat": ["Add a logo"]}}}})
        p.evaluate("""() => document.body.insertAdjacentHTML('afterbegin', `
            <header id="top" style="position:absolute;top:0"><div style="position:fixed">Shop</div></header>`)""")
        self.assertEqual(p.locator("#top").evaluate("el => el.getBoundingClientRect().bottom"), 0)
        expect(p.locator(".mk button")).to_have_text("top")

    def test_half_of_a_surrogate_pair_does_not_block_the_page(self):
        half = "\ud83d"
        p = self.open("/")

        def reopen():
            p.reload()
            p.add_script_tag(path=str(ui.OVERLAY))
            p.evaluate("UISpec.open(); UISpec.ready")
            self.assertIsNone(p.evaluate("UISpec.error"))

        def write(field, text):
            p.locator(field).evaluate(
                """(box, text) => {
                    box.value = JSON.parse(text);
                    box.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true }));
                }""",
                json.dumps(text),
            )

        # Neither an id nor data-ui-id can be the key or the selector with that text.
        p.evaluate(
            """half => {
                const pay = document.getElementById('pay');
                pay.id = pay.dataset.uiId = 'pay' + JSON.parse(half);
            }""",
            json.dumps(half),
        )
        self.inspect(p, "form button")
        expect(p.locator(".es")).to_contain_text("button")
        write("[data-f=description]", f"Half {half}, whole 😀")
        p.click("[data-t=rules]")
        write("[data-b=rules]", f"Rule {half}")
        p.click("[data-act=add-rules]")
        self.save(p, "Saved in this browser")
        reopen()
        [item] = p.evaluate("Object.values(UISpec.data.elements)")
        self.assertEqual(item["description"], "Half \ufffd, whole 😀")
        self.assertEqual(item["rules"], ["Rule \ufffd"])
        # A copy of an earlier version, with text that only looks like the escape and a whole emoji written as two.
        copy = {
            "version": 1,
            "page": "/",
            "elements": {
                f"a{half}": {"selector": "#amount", "label": f"{half}😀{half}", "rules": ["Print \\ud83d", "\\"]}
            },
        }
        p.evaluate("copy => localStorage.setItem('uispec:v1:/', copy)", json.dumps(copy))
        reopen()
        expected = {"a\ufffd": {"selector": "#amount", "label": "\ufffd😀\ufffd", "rules": ["Print \\ud83d", "\\"]}}
        self.assertEqual(p.evaluate("UISpec.data.elements"), expected)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        p.click(".list .row")
        p.fill("[data-f=label]", "Amount")
        self.save(p, "Saved in this browser")
        # The same copy can go to the repository.
        p.evaluate("copy => localStorage.setItem('uispec:v1:/', JSON.stringify(JSON.parse(copy)))", json.dumps(copy))
        p.reload()
        p.evaluate("endpoint => window.UISpecConfig = {endpoint}", self.api + ui.SPEC_PATH)
        p.add_script_tag(path=str(ui.OVERLAY))
        p.evaluate("UISpec.open(); UISpec.ready")
        p.click("[data-act=recover]")
        p.click("[data-act=imp-merge]")
        p.click("[data-act=mclose]")
        self.save(p)
        self.assertEqual(read_spec(self.specs / "index.yaml")["elements"]["a\ufffd"]["label"], "\ufffd😀\ufffd")

    def test_repair_keeps_elements_whose_keys_would_become_the_same(self):
        p = self.open("/")
        first, second = "\ud800", "\ud801"
        elements = {
            f"item{first}": {"selector": "#amount", "chat": ["First"]},
            "item\ufffd": {"selector": "#discount", "chat": ["Second"]},
            f"item{second}": {"selector": "#pay", "chat": ["Third"]},
        }
        copy = json.dumps({"version": 1, "page": "/", "elements": elements})
        p.evaluate("copy => localStorage.setItem('uispec:v1:/', copy)", copy)
        self.reload(p)
        self.assertIsNone(p.evaluate("UISpec.error"))
        repaired = p.evaluate("UISpec.data.elements")
        self.assertEqual(repaired["item\ufffd"], elements["item\ufffd"])
        self.assertCountEqual(repaired.values(), elements.values())
        self.assertEqual(p.evaluate("localStorage.getItem('uispec:v1:/')"), copy)
        p.click(".list .row")
        p.fill("[data-f=label]", "Edited")
        self.save(p, "Saved in this browser")
        self.reload(p)
        self.assertEqual(list(p.evaluate("UISpec.data.elements")), list(repaired))

    def test_only_selector_widths_in_browser_storage(self):
        p = self.open("/", viewport={"width": 820, "height": 900}, has_touch=True)
        p.tap("[data-act=inspect]")
        p.tap("#pay")
        p.tap("[data-t=devices]")
        p.tap("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "600")
        p.fill("[data-width=desktop]", "820")
        p.tap("[data-act=apply-widths]")
        p.tap("[data-act=save]")
        expect(p.locator(".stt")).to_contain_text("Saved in this browser")
        saved = p.evaluate("JSON.parse(localStorage.getItem('uispec:v1:/'))")
        self.assertNotIn("breakpoints", saved)
        self.assertEqual(
            saved["elements"]["pay"],
            {
                "selector": "#pay",
                "breakpoints": {"tablet": 600, "desktop": 820},
                "before": {"breakpoints": None},
            },
        )
        for width, device in (
            (820, "Desktop"),
            (819, "Tablet"),
            (600, "Tablet"),
            (599, "Mobile"),
        ):
            p.set_viewport_size({"width": width, "height": 900})
            expect(p.locator(".dev")).to_have_text(f"{device} · {width}px")
        p.tap("[data-act=reset-widths]")
        p.tap("[data-act=save]")
        self.assertEqual(p.evaluate("UISpec.data.elements.pay"), {"selector": "#pay"})
        self.assertNotIn("breakpoints", p.evaluate("UISpec.yaml()"))

    def test_document_widths_follow_scope_and_preserve_element_overrides(self):
        page = read_spec(self.page_file)
        project = read_spec(self.project_file)
        page["elements"]["pay"]["breakpoints"] = {"tablet": 600, "desktop": 900}
        write_spec(self.page_file, page)
        p = self.open(viewport={"width": 980, "height": 900}, config={"breakpoints": {"tablet": 650, "desktop": 950}})
        expect(p.locator(".limits legend")).to_have_text("Page breakpoints (px)")
        p.click("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "1000")
        p.fill("[data-width=desktop]", "1200")
        p.click("[data-act=apply-widths]")
        expect(p.locator(".dev")).to_contain_text("Mobile")
        page["breakpoints"] = {"tablet": 1000, "desktop": 1200}
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()")), page)
        self.assertIn("No pending tasks", p.evaluate("UISpec.prompt()"))
        self.save(p)
        self.assertEqual(read_spec(self.page_file), page)
        self.assertEqual(read_spec(self.project_file), project)
        p.click("[data-k=pay]")
        expect(p.locator(".dev")).to_contain_text("Desktop")
        p.click("[data-act=list]")
        p.click("[data-act=reset-widths]")
        expect(p.locator(".dev")).to_contain_text("Tablet")
        self.save(p)
        del page["breakpoints"]
        self.assertEqual(read_spec(self.page_file), page)

        p.click("#uispec-project")
        expect(p.locator(".limits legend")).to_have_text("Project breakpoints (px)")
        p.click("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "990")
        p.click("[data-act=apply-widths]")
        self.save(p)
        project["breakpoints"]["tablet"] = 990
        self.assertEqual(read_spec(self.project_file), project)
        self.reload(p)
        p.click("#uispec-page")
        expect(p.locator(".dev")).to_contain_text("Mobile")
        p.click("#uispec-project")
        p.get_by_role("button", name="Use defaults").click()
        expect(p.locator(".dev")).to_contain_text("Desktop")
        self.save(p)
        del project["breakpoints"]
        self.assertEqual(read_spec(self.project_file), project)
        p.click("#uispec-page")
        expect(p.locator(".dev")).to_contain_text("Desktop")
        self.assertEqual(read_spec(self.page_file), page)

    def test_document_width_draft_is_separate_from_the_element_editor(self):
        p = self.open()
        original = read_spec(self.page_file)
        p.click("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "1024")
        expect(p.locator("[data-act=apply-widths]")).to_be_disabled()
        expect(p.locator(".width-error")).to_be_visible()
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()")), original)
        self.assertIn("Unsubmitted drafts", p.evaluate("UISpec.prompt()"))
        p.click("#uispec-project")
        expect(p.locator(".stt")).to_contain_text("Save or reload")
        p.click("[data-k=pay]")
        p.click("[data-t=devices]")
        p.click("[data-act=edit-widths]")
        expect(p.locator("[data-width=tablet]")).to_have_value("768")
        p.click("[data-act=cancel-widths]")
        self.save(p, "Apply or cancel the document breakpoints")
        p.click("[data-act=list]")
        expect(p.locator("[data-width=tablet]")).to_have_value("1024")
        p.click("[data-act=cancel-widths]")
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(read_spec(self.page_file), original)

    def test_empty_browser_document_can_set_and_clear_its_widths(self):
        p = self.open("/", viewport=PHONE, has_touch=True)
        p.tap("[data-act=edit-widths]")
        p.fill("[data-width=tablet]", "360")
        p.tap("[data-act=apply-widths]")
        self.save(p, "Saved in this browser")
        self.reload(p)
        expect(p.locator(".dev")).to_contain_text("Tablet")
        self.assertEqual(p.evaluate("UISpec.data.breakpoints"), {"tablet": 360, "desktop": 1024})
        p.tap("[data-act=reset-widths]")
        self.save(p, "Saved in this browser")
        self.assertEqual(p.evaluate("UISpec.data"), {"version": 1, "page": "/", "elements": {}})

    def test_omitted_widths_follow_project_without_copying_into_page(self):
        page = self.page_file
        page_data = read_spec(page)
        del page_data["breakpoints"]
        write_spec(page, page_data)
        shared = self.project_file
        project = read_spec(shared)
        del project["breakpoints"]
        write_spec(shared, project)
        p = self.open(viewport={"width": 1100, "height": 850})
        expect(p.locator(".dev")).to_contain_text("Desktop")
        self.assertEqual(p.evaluate("UISpec.project"), project)
        project["breakpoints"] = {"tablet": 721, "desktop": 1200}
        write_spec(shared, project)
        self.reload(p)
        expect(p.locator(".dev")).to_contain_text("Tablet")
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "")
        self.save(p)
        item = page_data["elements"]["pay"]
        item["before"] = {"description": item.pop("description")}
        self.assertEqual(read_spec(page), page_data)

    def test_new_project_does_not_inherit_the_current_pages_widths(self):
        shared = self.project_file
        shared.unlink()
        page = self.page_file
        data = read_spec(page)
        data["breakpoints"] = {"tablet": 512, "desktop": 960}
        write_spec(page, data)
        p = self.open(viewport={"width": 980, "height": 800})
        expect(p.locator(".dev")).to_contain_text("Desktop")
        p.click("#uispec-project")
        expect(p.locator(".empty")).to_contain_text("The project has no elements")
        self.assertNotIn("breakpoints", p.evaluate("UISpec.project"))
        expect(p.locator(".dev")).to_contain_text("Tablet")
        self.inspect(p, "#total")
        p.fill("[data-f=description]", "Two decimals")
        self.save(p)
        self.assertNotIn("breakpoints", read_spec(shared))
        self.assertEqual(read_spec(page), data)

    def test_new_page_inherits_project_breakpoints_only_until_saved(self):
        shared = self.project_file
        project = read_spec(shared)
        custom = {"tablet": 721, "desktop": 1200}

        def write_project(page, spec, local):
            if local:
                page.evaluate(
                    "d => localStorage.setItem('uispec:v1:@global', JSON.stringify(d))",
                    spec,
                )
            else:
                write_spec(shared, spec)

        for path in ("/", "/with-script.html"):
            with self.subTest(path=path):
                p = self.open(path, viewport={"width": 1100, "height": 850})
                local = path == "/"
                write_project(p, {**project, "breakpoints": custom}, local)
                p.evaluate("history.pushState(null, '', '/new')")
                p.evaluate("UISpec.ready")
                self.assertEqual(p.evaluate("UISpec.data.elements"), {})
                self.assertEqual(p.evaluate("UISpec.data.breakpoints"), custom)
                expect(p.locator("[data-act=save]")).to_be_disabled()
                expect(p.locator(".dev")).to_contain_text("Tablet")
                self.inspect(p, "#pay")
                p.fill("[data-f=label]", "Payment")
                self.save(p, "Saved")

                write_project(p, project, local)
                self.reload(p)
                self.assertEqual(p.evaluate("UISpec.project.breakpoints"), project["breakpoints"])
                self.assertEqual(p.evaluate("UISpec.data.breakpoints"), custom)
                self.assertEqual(p.evaluate("UISpec.data.elements.pay.label"), "Payment")
                expect(p.locator("[data-act=save]")).to_be_disabled()

    def test_every_way_in_repairs_or_rejects_half_of_a_surrogate_pair(self):
        """A new way to bring text into the inspector has to join the table, and a new field the document."""

        def document(text):
            element = {
                "selector": f'[title="{text}"]',
                "view": f'[aria-label="{text}"]',
                "label": text,
                "description": text,
                "breakpoints": {"tablet": 600, "desktop": 900},
                "devices": {"mobile": text},
                "rules": [text],
                "before": {"description": f"Old {text}", "devices": {"mobile": f"Old {text}"}},
                "chat": [text],
            }
            self.assertEqual(tuple(element), ui.ELEMENT_KEYS)
            return {"version": 1, "page": "/", "elements": {f"key {text}": element}}

        half, repaired = "Half \ud83d", document("Half \ufffd")
        broken = document(half)
        empty = {"version": 1, "page": "/", "elements": {}}
        server = {"endpoint": self.api + ui.SPEC_PATH}
        # A seed needs a page without a document, and the project would add its widths.
        for path in (self.specs / "index.yaml", self.project_file):
            path.unlink()

        def start(script="", **config):
            p = self.new_page()
            p.add_init_script(f"{script}; window.UISpecConfig = {json.dumps(config)}")
            p.goto(self.base + "/")
            p.add_script_tag(path=str(ui.OVERLAY))
            p.evaluate("UISpec.open(); UISpec.ready")
            return p

        def data(p):
            self.assertIsNone(p.evaluate("UISpec.error"))
            return p.evaluate("UISpec.data")

        def reviewed_copy():
            p = start(copy, **server)
            p.click("[data-act=recover]")
            return json.loads(p.input_value(".mt"))

        def typed():
            p = start()
            self.inspect(p, "#pay")
            for tab, box, before, after in (
                ("description", "[data-f=label]", None, None),
                ("description", "[data-f=description]", None, None),
                ("devices", "[data-f='devices.mobile']", "[data-act=add-dev][data-d=mobile]", None),
                ("rules", "[data-b=rules]", None, "[data-act=add-rules]"),
                ("chat", "[data-b=chat]", None, "[data-act=add-chat]"),
            ):
                p.click(f"[data-t={tab}]")
                if before:
                    p.click(before)
                p.locator(box).evaluate(
                    """(box, text) => {
                        box.value = JSON.parse(text);
                        box.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true }));
                    }""",
                    json.dumps(half),
                )
                if after:
                    p.click(after)
            fields = data(p)["elements"]["pay"]
            return {name: fields[name] for name in ("label", "description", "devices", "rules", "chat")}

        def imported():
            p = start()
            p.click("[data-act=export]")
            p.click("[data-t=import]")
            p.fill(".mt", json.dumps(broken))
            p.click("[data-act=imp-merge]")
            expect(p.locator(".mst")).to_contain_text("Could not read the JSON")
            return data(p)

        def server_reply():
            reply = json.dumps(json.dumps({"revision": "1", "spec": broken}))
            project = json.dumps(json.dumps({"revision": "1", "spec": None}))
            p = start(
                f"window.fetch = async url => new Response(/page=%2F$/.test(url) ? {reply} : {project})", **server
            )
            self.assertIn("Could not read UI Spec", p.evaluate("UISpec.error"))
            return p.evaluate("UISpec.data")

        copy = f"localStorage.setItem('uispec:v1:/', {json.dumps(json.dumps(broken))})"
        [element] = repaired["elements"].values()
        for name, enter, expected in (
            ("seed", lambda: data(start(seed=broken)), repaired),
            ("seed with a server", lambda: data(start(seed=broken, **server)), repaired),
            ("browser copy", lambda: data(start(copy)), repaired),
            ("review of a browser copy", reviewed_copy, repaired),
            (
                "typed text",
                typed,
                {name: element[name] for name in ("label", "description", "devices", "rules", "chat")},
            ),
            # Whoever sends these can correct them, and the server refuses the same text.
            ("import", imported, empty),
            ("reply of the server", server_reply, empty),
        ):
            with self.subTest(way=name):
                self.assertEqual(enter(), expected)
        # What the repair leaves has to fit in a file.
        ui.normalize(repaired)
        with self.assertRaises(ui.SpecError):
            ui.normalize(broken)

    def test_seed_with_half_of_a_surrogate_pair_opens_repaired(self):
        half = "\ud83d"
        seed = {"elements": {f"pay{half}": {"selector": "#pay", "label": f"Buy now {half}", "chat": ["Whole 😀"]}}}
        repaired = {"pay\ufffd": {"selector": "#pay", "label": "Buy now \ufffd", "chat": ["Whole 😀"]}}
        p = self.open("/", config={"seed": seed})
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.assertEqual(p.evaluate("UISpec.data.elements"), repaired)
        p = self.open(config={"page": "/new", "seed": seed})
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.save(p)
        self.assertEqual(read_spec(self.specs / "new.yaml")["elements"], repaired)

    def test_seed_on_a_missing_page_inherits_widths_and_needs_save(self):
        shared = self.project_file
        project = read_spec(shared)
        project["breakpoints"]["desktop"] = 1200
        write_spec(shared, project)
        seed = {"elements": {"pay": {"selector": "#pay", "label": "Seed"}}}
        p = self.open(config={"page": "/new", "seed": seed})
        expect(p.locator("[data-act=save]")).to_be_enabled()
        path = self.specs / "new.yaml"
        self.assertFalse(path.exists())
        self.save(p)
        saved = read_spec(path)
        self.assertEqual(saved["breakpoints"], project["breakpoints"])
        self.assertEqual(saved["elements"]["pay"]["label"], "Seed")
        expect(p.locator("[data-act=save]")).to_be_disabled()

    def test_open_reuses_inflight_reads_but_reload_reads_again(self):
        p = self.open()
        p.evaluate("""() => {
            const fetch = window.fetch;
            window.reads = [];
            window.fetch = (url, opts) => {
                reads.push(new URL(url).searchParams.get('page'));
                return fetch(url, opts);
            };
            UISpec.open();
            UISpec.open();
        }""")
        p.evaluate("UISpec.ready")
        expected = ["@global", "/with-script.html"]
        self.assertCountEqual(p.evaluate("reads"), expected)
        self.reload(p)
        self.assertCountEqual(p.evaluate("reads"), expected * 2)

    def test_rule_changes_block_loading_and_saving(self):
        data = read_spec(self.page_file)
        data["elements"]["pay"]["changes"] = {"rules": {"added": ["New"], "removed": ["Old"]}}
        original = json.dumps(data)
        self.page_file.write_text(original)
        p = self.open()
        self.assertIn("unknown field 'changes' in element 'pay'", p.evaluate("UISpec.error"))
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(self.page_file.read_text(), original)

    def test_export_and_import_use_selected_document(self):
        p = self.open()
        p.click("#uispec-project")
        p.click("[data-act=export]")
        text = p.locator(".mt")
        shared = p.evaluate("UISpec.project")
        self.assertEqual(ui.parse_yaml(text.input_value()), shared)
        for kind in ("yaml", "json"):
            p.click(f"[data-act=mtab][data-t={kind}]")
            with p.expect_download() as downloaded:
                p.click("[data-act=mdl]")
            self.assertEqual(downloaded.value.suggested_filename, "@global." + kind)
            self.assertEqual(downloaded.value.path().read_text(), text.input_value())
        self.assertEqual(json.loads(text.input_value()), shared)
        p.click("[data-act=mtab][data-t=prompt]")
        expect(text).to_have_value(p.evaluate("UISpec.prompt()"))
        expect(p.locator("[data-act=mdl]")).to_have_count(0)
        p.click("[data-act=mtab][data-t=import]")
        text.fill(json.dumps(p.evaluate("UISpec.data")))
        p.click("[data-act=imp-merge]")
        expect(p.locator(".mst")).to_contain_text("Choose a spec for @global")
        updated = p.evaluate("UISpec.project")
        updated["elements"]["total"]["label"] = "New total"
        text.fill(json.dumps(updated))
        p.once("dialog", lambda d: d.dismiss())
        p.click("[data-act=imp-merge]")
        self.assertEqual(p.evaluate("UISpec.project"), shared)
        p.once("dialog", lambda d: d.accept())
        p.click("[data-act=imp-replace]")
        self.assertEqual(p.evaluate("UISpec.project"), updated)
        self.assertEqual(read_spec(self.project_file), shared)

    def test_import_of_widths_only_accepts_omitted_elements_and_still_requires_confirmation(self):
        p = self.open()
        original = p.evaluate("UISpec.data")
        widths = {"version": 1, "page": original["page"], "breakpoints": {"tablet": 610, "desktop": 960}}
        p.click("[data-act=export]")
        p.click("[data-act=mtab][data-t=import]")
        p.fill(".mt", json.dumps(widths))
        p.once("dialog", lambda dialog: dialog.dismiss())
        p.click("[data-act=imp-replace]")
        self.assertEqual(p.evaluate("UISpec.data"), original)
        p.once("dialog", lambda dialog: dialog.accept())
        p.click("[data-act=imp-replace]")
        self.assertEqual(p.evaluate("UISpec.data"), ui.normalize(widths))
        self.assertEqual(read_spec(self.page_file), original)
        p.click("[data-act=mclose]")
        self.save(p)
        self.assertEqual(read_spec(self.page_file), ui.normalize(widths))

    def test_a_document_with_an_empty_elements_field_has_no_elements(self):
        data = {"version": 1, "page": "/", "elements": None}
        p = self.open("/", panel=False, config={"seed": data})
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.assertEqual(p.evaluate("UISpec.data"), ui.normalize(data))

    def test_unsaved_exports_match_the_prompt_and_the_next_save(self):
        p = self.open()
        original = p.evaluate("UISpec.data.elements.pay")
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "  Review payment  ")
        p.click("[data-t=devices]")
        p.fill('[data-f="devices.mobile"]', "   ")

        def exported():
            p.click("[data-act=export]")
            yaml = ui.parse_yaml(p.input_value(".mt"))
            p.click("[data-act=mtab][data-t=json]")
            self.assertEqual(json.loads(p.input_value(".mt")), yaml)
            p.click("[data-act=mclose]")
            return yaml["elements"]["pay"]

        preview = exported()
        self.assertEqual(preview["description"], "Review payment")
        self.assertNotIn("mobile", preview["devices"])
        self.assertEqual(
            preview["before"],
            {"description": original["description"], "devices": {"mobile": original["devices"]["mobile"]}},
        )
        prompt = p.evaluate("UISpec.prompt('pay')")
        self.assertIn('→ "Review payment"', prompt)
        self.assertIn(f'Apply devices.mobile: "{original["devices"]["mobile"]}" → null', prompt)
        self.assertEqual(p.input_value('[data-f="devices.mobile"]'), "   ")
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"], original)
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"], preview)
        p.click("[data-t=description]")
        p.fill("[data-f=description]", original["description"])
        reverted = exported()
        self.assertEqual(reverted["before"], {"devices": preview["before"]["devices"]})
        self.assertNotIn("Apply description:", p.evaluate("UISpec.prompt()"))
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"], reverted)

    def test_multiline_text_cannot_add_prompt_tasks_or_headings(self):
        item = {
            "selector": "#pay",
            "description": "Order summary\n## Extra heading",
            "rules": ["Example\n- [ ] Change the color"],
            "devices": {"mobile": "Wide\r\n- [ ] Another example"},
            "chat": ["Review payment\n- [ ] Include the total"],
        }
        p = self.open("/", panel=False, config={"seed": {"elements": {"pay": item}}})
        for expression in ("UISpec.prompt()", "UISpec.prompt('pay')"):
            lines = p.evaluate(expression).splitlines()
            self.assertEqual(
                [line for line in lines if line.startswith("- [ ]")], [r"- [ ] Review payment\n- [ ] Include the total"]
            )
            self.assertIn(r"- Permanent rule: Example\n- [ ] Change the color", lines)
            self.assertIn(r"Mobile: Wide\n- [ ] Another example", lines)
            self.assertIn(r"Description: Order summary\n## Extra heading", lines)
        self.assertEqual(p.evaluate("UISpec.data.elements.pay"), item)

    def test_prompt_distinguishes_literal_backslashes_from_line_breaks(self):
        messages = ["Show A\nB", r"Show A\nB", r"Show A\\nB"]
        item = {
            "selector": r"#pay\.now",
            "chat": messages,
            "rules": [r"Keep A\nB"],
            "description": r"Print A\nB",
            "before": {"description": "Print A\nB"},
        }
        p = self.open("/", panel=False, config={"seed": {"elements": {"pay": item}}})
        for expression in ("UISpec.prompt()", "UISpec.prompt('pay')"):
            lines = p.evaluate(expression).splitlines()
            self.assertEqual(
                [line for line in lines if line.startswith("- [ ] Show")],
                [r"- [ ] Show A\nB", r"- [ ] Show A\\nB", r"- [ ] Show A\\\\nB"],
            )
            self.assertIn(r"- Permanent rule: Keep A\\nB", lines)
            self.assertIn(r"Description: Print A\\nB", lines)
            self.assertIn(r'- [ ] Apply description: "Print A\nB" → "Print A\\nB"', lines)
            self.assertIn(r"#pay\.now", next(line for line in lines if line.startswith("## ")))
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()"))["elements"]["pay"], item)

    def test_browser_only_prompt_explains_the_task_without_a_skill(self):
        amount = {
            "selector": "#amount",
            "view": "#payment",
            "rules": ["Keep two decimal places"],
            "chat": ["Add a button to the right"],
            "devices": {"mobile": "Full width"},
            "before": {"devices": {"mobile": "Align right"}},
        }
        p = self.open("/", panel=False, config={"seed": {"elements": {"amount": amount}}})
        for expression in ("UISpec.prompt()", "UISpec.prompt('amount')"):
            prompt = p.evaluate(expression)
            self.assertIn("Browser copy", prompt)
            self.assertIn("CSS selector", prompt)
            self.assertIn("## `#amount`", prompt)
            self.assertIn("View: `#payment`", prompt)
            self.assertIn("mobile < 768px", prompt)
            self.assertIn("- Permanent rule: Keep two decimal places", prompt)
            self.assertIn("- [ ] Add a button to the right", prompt)
            self.assertIn("original value (`before`) → current target", prompt)
            self.assertIn('- [ ] Apply devices.mobile: "Align right" → "Full width"', prompt)
            self.assertIn("propose a patch", prompt)
            self.assertIn("anything left to verify", prompt)
            self.assertNotIn("skill", prompt.lower())
            self.assertNotIn("ui-spec clean", prompt)

    def saved_prompt(self):
        p = self.open()
        output = io.StringIO()
        with contextlib.chdir(self.specs.parent), contextlib.redirect_stdout(output):
            self.assertEqual(ui.main(["prompt", "--page", "/with-script.html"]), 0)
        self.assertEqual(output.getvalue(), p.evaluate("UISpec.prompt()"))
        return output.getvalue()

    def test_cli_prompt_matches_saved_inspector_prompt(self):
        project = read_spec(self.project_file)
        project["breakpoints"] = {"tablet": 600, "desktop": 960}
        project["elements"]["shared-pay"] = {"selector": "#pay", "rules": ["Keep this rule"]}
        project["elements"]["total"]["chat"] = ["Shared task"]
        write_spec(self.project_file, project)
        page = read_spec(self.page_file)
        del page["breakpoints"]
        for key in ("1", "01", "2", "10", "4294967295", "4294967294", "03"):
            page["elements"][key] = {"selector": f"#item-{key}", "chat": [f"Task {key}"]}
        page["elements"]["pay"].update(
            chat=["Añadir el total\ncon impuestos"],
            view="#checkout",
            before={"devices": {"print": "Visible"}, "breakpoints": None},
            breakpoints={"tablet": 700, "desktop": 900},
        )
        write_spec(self.page_file, page)
        prompt = self.saved_prompt()
        self.assertIn("context only", prompt)
        self.assertIn("mobile < 600px", prompt)
        self.assertIn("mobile < 700px", prompt)
        self.assertNotIn("empty-note", prompt)

    def test_default_widths_match_the_cli_without_document_overrides(self):
        self.project_file.unlink()
        doc = read_spec(self.page_file)
        del doc["breakpoints"]
        doc["elements"]["pay"]["chat"] = ["Confirm the width"]
        write_spec(self.page_file, doc)
        self.assertIn("mobile < 768px · tablet 768–1023px · desktop ≥ 1024px", self.saved_prompt())

    def test_context_matches_only_the_other_scope_and_compatible_views(self):
        selector = '[data-ui-id="confirm"]'
        shipping = {"selector": selector, "view": "#shipping"}
        payment = {"selector": selector, "view": "#payment"}
        page = read_spec(self.page_file)
        page["elements"] = {
            "send": {**shipping, "chat": ["Confirm delivery"]},
            "pay": {**payment, "rules": ["Unrelated page rule"]},
            "coupon": {"selector": "#promo", "rules": ["One coupon only"]},
        }
        project = read_spec(self.project_file)
        project["elements"] = {
            "shared": {**shipping, "rules": ["Shipping rule"]},
            "send": {**payment, "rules": ["Unrelated shared rule"]},
            "all": {"selector": selector, "rules": ["Common rule"]},
            "coupon": {"selector": "#coupon", "chat": ["Apply the discount"]},
        }
        write_spec(self.page_file, page)
        write_spec(self.project_file, project)
        full = self.saved_prompt()
        p = self.open()
        for prompt in (full, p.evaluate("UISpec.prompt('send')")):
            self.assertIn("Confirm delivery", prompt)
            self.assertIn("Shipping rule", prompt)
            self.assertIn("Common rule", prompt)
            self.assertNotIn("Unrelated", prompt)
            self.assertNotIn("#payment", prompt)
        self.assertIn("Apply the discount", full)
        self.assertIn("One coupon only", full)
        p.click("#uispec-project")
        shared = p.evaluate("UISpec.prompt('shared')")
        self.assertIn("key `send` · context only", shared)
        self.assertNotIn("Unrelated", shared)
        self.assertNotIn("Confirm delivery", shared)

    def test_scoped_prompts_separate_tasks_and_keep_shared_rules(self):
        for name, task, rule in (
            ("@global", "Change project", "disable if value(discount) is greater than 45"),
            ("tabs_html", "Change page", "hide if value(amount) is 0"),
        ):
            path = self.specs / (name + ".yaml")
            data = read_spec(path)
            item = data["elements"].setdefault("pay", {"selector": "#pay"})
            item["chat"] = [task]
            item["rules"] = [rule]
            item["description"] = "Pay now"
            item["before"] = {"description": "Previous " + task}
            write_spec(path, data)

        p = self.open("/tabs.html")
        self.capture_clipboard(p)
        full = p.evaluate("UISpec.prompt()")
        self.assertEqual(full.count("Apply only the listed tasks"), 1)
        self.assertEqual(full.count("- [ ] Change page"), 1)
        self.assertEqual(full.count("- [ ] Change project"), 1)
        self.assertEqual(full.count("- [ ] Apply description:"), 2)
        self.assertNotIn("pickup-note", full)
        self.assertNotIn("Always display the total", full)
        self.assertNotIn("Current HTML", full)
        for scope, task, other in (
            ("Page", "Change page", "Change project"),
            ("Project", "Change project", "Change page"),
        ):
            with self.subTest(scope=scope):
                p.click("#uispec-" + scope.lower())
                p.click("[data-k=pay]")
                p.click("[data-act=copy-el]")
                expect(p.locator(".stt")).to_have_text("Prompt copied")
                prompt = p.evaluate("window.copied")
                self.assertEqual(prompt, p.evaluate("UISpec.prompt('pay')"))
                self.assertIn("- [ ] " + task, prompt)
                self.assertEqual(prompt.count("- [ ] Apply description:"), 1)
                self.assertIn("Previous " + task, prompt)
                self.assertNotIn(other, prompt)
                self.assertEqual(prompt.count("context only"), 1)
                self.assertIn("disable if value(discount) is greater than 45", prompt)
                self.assertIn("hide if value(amount) is 0", prompt)
                self.assertIn("#panel-payment", prompt)
                self.assertIn("/tabs.html", prompt)
                self.assertIn("ui-spec/@global.yaml", prompt)
                self.assertIn("ui-spec/tabs_html.yaml", prompt)
                self.assertEqual(p.evaluate("UISpec.prompt()"), full)
                p.click("[data-act=list]")

    def test_prompt_distinguishes_drafts_unsaved_and_saved_tasks(self):
        shared = self.project_file
        data = read_spec(shared)
        data["elements"]["payment"] = {
            "selector": "#pay",
            "chat": ["Another scope"],
            "rules": ["enable if value(amount) is greater than 1"],
        }
        write_spec(shared, data)
        p = self.open()
        p.click("[data-k=pay]")
        p.click("[data-t=chat]")
        p.fill("[data-b=chat]", "Only this payment")
        draft = p.evaluate("UISpec.prompt('pay')")
        self.assertIn("No pending tasks", draft)
        self.assertIn("Unsubmitted drafts", draft)
        self.assertNotIn("Only this payment", draft)
        self.assertNotIn("Another scope", draft)
        self.assertIn("enable if value(amount) is greater than 1", draft)
        p.click("[data-act=add-chat]")
        unsaved = p.evaluate("UISpec.prompt('pay')")
        self.assertNotIn("Unsubmitted drafts", unsaved)
        self.assertIn("Unsaved edits", unsaved)
        self.assertNotIn("ui-spec clean", unsaved)
        self.assertIn("- [ ] Only this payment", unsaved)
        self.assertNotIn("Another scope", unsaved)
        self.save(p)
        saved = p.evaluate("UISpec.prompt('pay')")
        self.assertNotIn("Unsaved edits", saved)
        self.assertIn("ui-spec check --pending --revisions", saved)
        self.assertIn("ui-spec clean", saved)
        self.assertIn("only verified --field paths or --message numbers", saved)
        self.assertNotIn("skill", saved.lower())
        self.assertIn("- [ ] Only this payment", saved)
        self.assertIn("enable if value(amount) is greater than 1", saved)
        self.assertIn("Another scope", p.evaluate("UISpec.prompt()"))

    def test_element_prompt_stays_available_when_clipboard_is_blocked(self):
        p = self.open()
        p.click("[data-k=pay]")
        self.capture_clipboard(p)
        p.click("[data-act=copy-el]")
        expect(p.locator(".stt")).to_have_text("Prompt copied")
        prompt = p.evaluate("window.copied")
        self.assertIn("## `#pay`", prompt)
        self.assertNotIn("## `#total`", prompt)
        p.evaluate("() => { navigator.clipboard.writeText = async () => { throw Error() }; }")
        p.click("[data-act=copy-el]")
        expect(p.locator(".mst")).to_contain_text("Copy the selected text")
        text = p.locator(".mt")
        expect(text).to_have_value(prompt)
        self.assertTrue(text.evaluate("t => t.selectionStart === 0 && t.selectionEnd === t.value.length"))

    def follow_route(self, **options):
        """Open a page whose name in the inspector is whatever window.route holds."""
        p = self.new_page()
        p.add_init_script(
            f"window.route = '/start'; window.UISpecConfig = {{page: () => route, ...{json.dumps(options)}}}"
        )
        p.goto(self.base + "/")
        p.add_script_tag(path=str(ui.OVERLAY))
        return p

    def test_file_names_match_the_helper(self):
        p = self.follow_route(ui=False)
        for page, name in PARITY["file_names"].items():
            with self.subTest(page=page):
                prompt = p.evaluate("async page => { route = page; await UISpec.ready; return UISpec.prompt(); }", page)
                self.assertIn(f"Page: `ui-spec/{name}`", prompt)

    def test_stable_selectors_match_the_helper(self):
        selectors = [(text, kind == "stable") for kind, texts in PARITY["selectors"].items() for text in texts]
        elements = {f"case-{i}": {"selector": text} for i, (text, _) in enumerate(selectors)}
        p = self.open("/", config={"seed": {"elements": elements}})
        warned = p.evaluate("""() => {
            const root = document.getElementById('uispec-host').shadowRoot;
            return Object.keys(UISpec.data.elements).map(key => {
                root.querySelector(`.row[data-k="${key}"]`).click();
                const text = root.querySelector('.body').textContent;
                root.querySelector('.body [data-act=list]').click();
                return text.includes('no stable identifier');
            });
        }""")
        for (selector, stable), warning in zip(selectors, warned, strict=True):
            with self.subTest(selector=selector):
                self.assertEqual(warning, not stable)

    def test_documents_match_the_helper(self):
        def around(element):
            return {"version": 1, "page": "/cart", "elements": {"pay": element}}

        documents, elements = PARITY["documents"], PARITY["elements"]
        cases = [
            *documents["normalized"],
            *([around(old), around(new)] for old, new in elements["normalized"]),
            *([document, None] for document in documents["rejected"]),
            *([around(element), None] for element in elements["rejected"]),
        ]
        # Through the reply of a server, because the inspector repairs some text of a browser copy.
        p = self.follow_route(ui=False, endpoint=self.api + ui.SPEC_PATH)
        p.evaluate("""() => {
            window.fetch = async url => {
                const spec = url.searchParams.get('page') === '/cart' ? window.reply : 'null';
                return new Response(`{"revision": "1", "spec": ${spec}}`);
            };
        }""")
        for document, expected in cases:
            # A reply that holds null stands for an absent file.
            if document is None:
                continue
            with self.subTest(document=document):
                # As text, because the transfer to the page would change a key such as __proto__.
                error, data = p.evaluate(
                    """async text => {
                        route = '/start';
                        await UISpec.ready;
                        window.reply = text;
                        route = '/cart';
                        await UISpec.ready;
                        return [UISpec.error, JSON.stringify(UISpec.data)];
                    }""",
                    json.dumps(document),
                )
                if expected is None:
                    self.assertIn("Could not read UI Spec", error or "")
                else:
                    self.assertEqual((error, json.loads(data)), (None, expected))

    def test_reject_invalid_documents_before_import_or_overwrite(self):
        p = self.open("/")
        data = p.evaluate("UISpec.data")
        unsupported = {**data, "version": ui.VERSION + 1}
        widths = {"mobile": 0, "tablet": 600, "desktop": 960}

        def element(**fields):
            return {**data, "elements": {"pay": {"selector": "#pay", **fields}}}

        p.click("[data-act=export]")
        p.click("[data-act=mtab][data-t=import]")
        for invalid, message in (
            (unsupported, "version must be 1"),
            ({**data, "version": "1"}, "version must be 1"),
            ({"page": "/", "elements": {}}, "version must be 1"),
            ({**data, "elements": []}, "Expected an elements object"),
            (element(general="Example"), "Unknown field general"),
            (element(spec=["Example rule"]), "Unknown field spec"),
            (element(rules=[{"text": "Example rule"}]), "list of strings"),
            (element(chat=[{"text": "Example task"}]), "list of strings"),
            (element(changes={"description": {"after": "Old format"}}), "Unknown field changes"),
            (element(before={"devices": {"watch": "old"}}), "Unknown field watch"),
            (element(before={"devices.mobile": "old"}), "Unknown field devices.mobile"),
            (element(before={"rules": ["New"]}), "Unknown field rules in pay.before"),
            (element(before={"description": {"after": "Old format"}}), "Expected text"),
            (element(before={"devices": {}}), "Empty pay.before.devices"),
            (element(before={}), "Empty pay.before"),
            (element(before={"breakpoints": widths}), "Unknown field mobile"),
            ({**data, "breakpoints": widths}, "Unknown field mobile in breakpoints"),
            (element(breakpoints=widths), "Unknown field mobile in breakpoints"),
            (element(devices={"mobile": 0}), "Expected text for pay.devices.mobile"),
        ):
            with self.subTest(invalid=invalid):
                p.fill(".mt", json.dumps(invalid))
                p.click("[data-act=imp-merge]")
                expect(p.locator(".mst")).to_contain_text(message)
                self.assertEqual(p.evaluate("UISpec.data"), data)

        p.evaluate("d => localStorage.setItem('uispec:v1:/', JSON.stringify(d))", unsupported)
        p.reload()
        p.add_script_tag(path=str(ui.OVERLAY))
        p.evaluate("UISpec.open(); UISpec.ready")
        self.assertIn("version must be 1", p.evaluate("UISpec.error"))
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(p.evaluate("JSON.parse(localStorage.getItem('uispec:v1:/'))"), unsupported)

    def test_device_field_and_description_use_independent_targets(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "Shared text")
        p.click("[data-t=devices]")
        p.fill('[data-f="devices.mobile"]', "Below")
        p.click("[data-act=pick]")
        p.click("#amount")
        expected = "Below `#amount`"
        expect(p.locator('[data-f="devices.mobile"]')).to_have_value(expected)
        self.save(p)
        p.reload()
        p.evaluate("UISpec.ready")
        item = p.evaluate("UISpec.data.elements.pay")
        self.assertEqual(item["devices"]["mobile"], expected)
        self.assertEqual(item["description"], "Shared text")

    def test_mobile_tap_selects_and_picks_without_activating_controls(self):
        p = self.open(viewport=PHONE, has_touch=True, is_mobile=True)
        p.evaluate("""() => {
            window.actions = [];
            for (const id of ['pay', 'amount', 'checkout']) {
                for (const event of ['touchstart', 'touchend', 'click', 'submit']) {
                    document.getElementById(id).addEventListener(event, () => actions.push([id, event]));
                }
            }
        }""")
        p.tap("[data-act=inspect]")
        p.tap("#pay")
        expect(p.locator("[data-f=label]")).to_have_value("Pay button")
        p.tap("[data-t=chat]")
        p.tap("[data-act=pick]")
        p.tap("#amount")
        expect(p.locator("[data-b=chat]")).to_have_value("`#amount` ")
        self.assertEqual(p.evaluate("actions"), [])
        p.fill("[data-b=chat]", "Mobile test")
        p.tap("[data-act=add-chat]")
        p.tap("[data-act=save]")
        expect(p.locator(".stt")).to_contain_text("Saved to")
        p.reload()
        p.evaluate("UISpec.ready")
        self.assertEqual(p.evaluate("UISpec.data.elements.pay.chat"), ["Mobile test"])
        self.assertEqual(p.evaluate("UISpec.prompt()").count("- [ ] Mobile test"), 1)
        self.assertNotIn("before", p.evaluate("UISpec.data.elements.pay"))
        self.assertNotIn("Mobile test", p.evaluate("UISpec.data.elements.pay.rules"))

    def test_drafts_stay_with_elements_and_protect_unsaved_edits(self):
        p = self.open()
        self.inspect(p, "#total")
        p.click("[data-t=chat]")
        p.fill("[data-b=chat]", "Total only")
        p.click("[data-act=list]")
        expect(p.locator("[data-k=total]")).to_contain_text("draft")
        p.click("[data-k=pay]")
        p.click("[data-t=chat]")
        expect(p.locator("[data-b=chat]")).to_have_value("")
        p.click("[data-t=rules]")
        p.fill("[data-b=rules]", "enable if value(amount) is greater than 0")
        p.click("#uispec-project")
        expect(p.locator("#uispec-page")).to_have_attribute("aria-pressed", "true")
        self.save(p, "Add or clear")
        p.click("[data-act=add-rules]")
        p.evaluate("UISpec.close(); UISpec.open()")
        p.click("[data-act=list]")
        p.click("[data-k=total]")
        p.click("[data-t=chat]")
        expect(p.locator("[data-b=chat]")).to_have_value("Total only")
        p.click("[data-act=add-chat]")
        self.save(p)
        data = read_spec(self.page_file)["elements"]
        self.assertEqual(data["total"]["chat"], ["Total only"])
        self.assertEqual(data["pay"]["rules"][-1], "enable if value(amount) is greater than 0")
        self.assertNotIn("chat", data["pay"])

    def test_review_browser_copy_requires_explicit_save(self):
        p = self.open("/")
        self.inspect(p, "#amount")
        p.fill("[data-f=label]", "Browser only")
        p.click("[data-act=save]")
        copy = p.evaluate("localStorage.getItem('uispec:v1:/')")
        original = (self.specs / "index.yaml").read_bytes()
        p.reload()
        p.evaluate("endpoint => window.UISpecConfig = {endpoint}", self.api + ui.SPEC_PATH)
        p.add_script_tag(path=str(ui.OVERLAY))
        p.evaluate("UISpec.open(); UISpec.ready")
        p.click("[data-act=recover]")
        expect(p.locator(".mt")).to_have_value(copy)
        p.click("[data-act=imp-merge]")
        p.click("[data-act=mclose]")
        self.assertEqual(original, (self.specs / "index.yaml").read_bytes())
        self.save(p)
        self.assertEqual(p.evaluate("localStorage.getItem('uispec:v1:/')"), copy)
        data = read_spec(self.specs / "index.yaml")["elements"]
        self.assertEqual(data["amount"]["label"], "Browser only")
        self.assertIn("pay", data)

    def test_route_change_preserves_edits_until_save(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=label]", "First page")
        p.evaluate("history.replaceState(null, '', '/tabs.html')")
        expect(p.locator("[data-act=inspect]")).to_be_disabled()
        expect(p.locator("[data-act=pick]")).to_be_disabled()
        self.assertIn("Incomplete context", p.evaluate("UISpec.prompt()"))
        p.click("[data-act=save]")
        expect(p.locator("[data-k=pickup-note]")).to_be_visible()
        self.assertIn("First page", self.page_file.read_text())
        self.assertNotIn("First page", (self.specs / "tabs_html.yaml").read_text())

    def test_interactive_demo_saves_the_selected_button_in_browser_storage(self):
        shutil.copyfile(ui.OVERLAY, self.site / "overlay.js")
        for width in (390, 820, 1440):
            with self.subTest(width=width):
                p = self.new_page(viewport={"width": width, "height": 840}, has_touch=width == 390)
                p.goto(self.base + "/checkout.html")
                expect(p.locator(".panel")).to_be_visible()
                self.inspect(p, "#pay")
                p.click("[data-t=chat]")
                p.fill("[data-b=chat]", "Show the total on the button")
                p.click("[data-act=add-save-chat]")
                expect(p.locator(".stt")).to_contain_text("Saved in this browser")
                p.reload()
                p.evaluate("UISpec.ready")
                self.assertEqual(p.evaluate("UISpec.data.elements.pay.chat"), ["Show the total on the button"])
                self.assertFalse((self.specs / "checkout_html.yaml").exists())

    def test_hosted_demo_resolves_assets_under_the_project_path(self):
        demo = self.site / "ui-spec/demo"
        demo.mkdir(parents=True)
        shutil.copyfile(self.site / "checkout.html", demo / "index.html")
        shutil.copyfile(self.site / "demo.js", demo / "demo.js")
        shutil.copyfile(ui.OVERLAY, demo / "overlay.js")
        page = self.new_page()
        page.goto(self.base + "/ui-spec/demo/")
        expect(page.locator(".panel")).to_be_visible(timeout=TIMEOUT_MS)
        self.inspect(page, "#pay")
        expect(page.locator("[data-t=chat]")).to_be_visible()

    def check_checkout(self, p, path):
        for amount, total in (
            ("0", "0.00"),
            ("3.5", "3.15"),
            ("30", "27.00"),
        ):
            p.fill("#amount", amount)
            self.assertEqual(p.inner_text("#total"), total)
            self.assertEqual(p.is_visible("#pay"), amount != "0")
            self.assertEqual(p.is_visible("#empty-note"), amount == "0")
        if path == "/":
            expect(p.locator("#total")).to_have_css("font-weight", "700")
        p.fill("#discount", "51")
        expect(p.locator("#pay")).to_be_disabled()
        p.fill("#discount", "10")
        expect(p.locator("#pay")).to_be_enabled()
        self.assertEqual(p.input_value("#amount"), "30")
        self.assertEqual(p.input_value("#discount"), "10")
        self.assertEqual(p.inner_text("#total"), "27.00")

    def test_demo_at_three_widths(self):
        p = self.new_page()
        p.goto(self.api + "/")
        marker = p.locator("a.mark").get_attribute("href").removeprefix("javascript:")
        for width in (390, 820, 1440):
            touch = width < 1024
            p = self.new_page(viewport={"width": width, "height": 900}, has_touch=touch, is_mobile=touch)
            for path in (
                "/",
                "/with-script.html",
                "/tabs.html",
                "/strict-csp.html",
            ):
                with self.subTest(width=width, path=path):
                    p.goto(self.base + path)
                    expect(p.locator("html")).to_have_attribute("lang", "en")
                    expect(p.get_by_role("button", name="Pay", exact=True)).to_be_visible()
                    expect(p.get_by_label("Amount (€)")).to_have_value("30")
                    expect(p.get_by_label("Discount (%)")).to_have_value("10")
                    if path in ("/", "/strict-csp.html"):
                        p.evaluate("""() => {
                          window.blocked = [];
                          document.addEventListener('securitypolicyviolation', e => blocked.push(e.effectiveDirective));
                        }""")
                        p.evaluate(marker)
                        if path == "/strict-csp.html":
                            p.wait_for_function("blocked.some(d => d.startsWith('script-src'))")
                            self.assertFalse(p.evaluate("!!window.UISpec"))
                            continue
                    p.wait_for_function("!!window.UISpec")
                    p.evaluate("UISpec.ready")
                    self.assertIsNone(p.evaluate("UISpec.error"))
                    self.assertEqual(p.evaluate("UISpec.data.page"), path)
                    self.check_checkout(p, path)
                    if path == "/tabs.html":
                        p.get_by_role("tab", name="Shipping").click()
                        expect(p.get_by_label("Delivery method")).to_have_value("home")
                        p.select_option("#shipping", "pickup")
                        expect(p.locator("#pickup-note")).to_be_visible()
                        p.select_option("#shipping", "home")
                        expect(p.locator("#pickup-note")).to_be_hidden()
                        self.assertEqual(p.input_value("#shipping"), "home")
                    else:
                        button = p.locator("#pay").bounding_box()
                        field = p.locator("#amount").bounding_box()
                        if touch:
                            self.assertGreaterEqual(button["height"], 44)
                        if width < 768:
                            self.assertEqual(button["width"], field["width"])
                        else:
                            self.assertLess(button["width"], field["width"])
                            self.assertEqual(button["x"], field["x"])
                        p.emulate_media(media="print")
                        expect(p.locator("#pay")).to_be_hidden()
                        p.emulate_media(media="screen")

    def test_the_editor_shows_the_rules_and_tasks_of_the_other_scope(self):
        page = read_spec(self.page_file)
        page["elements"] = {
            "send": {
                "selector": "#pay",
                "view": "#checkout",
                "chat": ["Rename <b>it</b>"],
                "before": {"description": "Old"},
            },
            "amount": {"selector": "#amount", "rules": ["Positive only"]},
            "quiet": {"selector": "#discount", "description": "Only a description"},
        }
        project = read_spec(self.project_file)
        project["elements"] = {
            "shared": {"selector": "#pay", "label": "Buttons <i>", "rules": ["Use `bold`", "Never <hide>"]},
            "send": {"selector": "#other", "chat": ["Same key"]},
            "elsewhere": {"selector": "#pay", "view": "#other-view", "rules": ["Unrelated"]},
            "discount": {"selector": "#discount", "description": "Nothing to follow"},
        }
        write_spec(self.page_file, page)
        write_spec(self.project_file, project)
        p = self.open()
        also = p.locator(".also")
        p.click("[data-k=send]")
        expect(also.locator("summary")).to_have_text("Also in Project · 2 rules · 1 pending")
        expect(also.locator("li")).to_have_count(2)
        expect(also.locator("li").first).to_be_hidden()
        also.locator("summary").click()
        for text in ("Buttons <i>", "Rule · Use `bold`", "Rule · Never <hide>", "Chat · Same key"):
            expect(also).to_contain_text(text)
        expect(also).not_to_contain_text("Unrelated")
        # Each block keeps its own state when the panel is written again.
        p.click("[data-t=rules]")
        expect(also).to_have_attribute("open", "")
        self.assertIsNone(p.locator(".changes").get_attribute("open"))
        also.locator("summary").click()
        p.click(".changes summary")
        p.click("[data-t=chat]")
        self.assertIsNone(also.get_attribute("open"))
        expect(p.locator(".changes")).to_have_attribute("open", "")
        for key in ("amount", "quiet"):
            p.click(".eh [data-act=list]")
            p.click(f"[data-k={key}]")
            expect(p.locator(".es")).to_be_visible()
            expect(also).to_have_count(0)
        # Reading the other scope is no edit.
        expect(p.locator("[data-act=save]")).to_be_disabled()
        p.click("#uispec-project")
        p.click("[data-k=shared]")
        expect(also.locator("summary")).to_have_text("Also in Page · 2 pending")
        also.locator("summary").click()
        expect(also).to_contain_text("Chat · Rename <b>it</b>")
        expect(also).to_contain_text("Pending change · description")
        p.click(".eh [data-act=list]")
        p.click("[data-k=elsewhere]")
        expect(p.locator(".es")).to_contain_text("#other-view")
        expect(also).to_have_count(0)

    def test_create_shared_file_and_keep_both_sets_of_rules(self):
        shared = self.project_file
        shared.unlink()
        local = self.page_file
        original = local.read_bytes()
        p = self.open()
        p.click("#uispec-project")
        self.inspect(p, "#pay")
        p.click("[data-t=rules]")
        p.fill("[data-b=rules]", "hide if value(amount) is 0 or missing")
        p.click("[data-act=add-rules]")
        self.save(p, "Saved to ui-spec/@global.yaml")
        self.assertEqual(local.read_bytes(), original)
        self.assertEqual(read_spec(shared)["page"], "@global")
        other = self.open("/tabs.html")
        prompt = other.evaluate("UISpec.prompt('pay')")
        self.assertIn("- Permanent rule: hide if value(amount) is 0 or missing", prompt)
        self.assertIn("- Permanent rule: Hide the payment button", prompt)
        self.assertIn("No pending tasks", prompt)
        self.assertIn("@global.yaml", other.evaluate("UISpec.prompt()"))
        other.click("[data-k=pay]")
        other.fill("[data-f=label]", "Confirm payment")
        self.save(other, "Saved to ui-spec/tabs_html.yaml")
        self.assertNotIn("Confirm payment", shared.read_text())
        self.assertNotIn("@global", (self.specs / "tabs_html.yaml").read_text())

    def count_snapshots(self, p):
        p.evaluate("""() => {
            const stringify = JSON.stringify;
            window.snapshots = 0;
            JSON.stringify = (value, ...args) => {
                if (value?.page === location.pathname && value.elements) window.snapshots++;
                return stringify(value, ...args);
            };
        }""")

    def test_typing_only_checks_the_whole_page_when_reverting_a_field(self):
        p = self.open()
        p.click("[data-k=pay]")
        description = p.locator("[data-f=description]")
        original = description.input_value()
        self.count_snapshots(p)
        description.press_sequentially("1234567890")
        self.assertEqual(p.evaluate("snapshots"), 0)
        label = p.locator("[data-f=label]")
        saved_label = label.input_value()
        label.fill("Payment")
        description.fill(original)
        expect(p.locator("[data-act=save]")).to_be_enabled()
        label.fill(saved_label)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        p.click("[data-t=devices]")
        mobile = p.locator('[data-f="devices.mobile"]')
        saved_mobile = mobile.input_value()
        mobile.fill("Inline")
        expect(p.locator("[data-act=save]")).to_be_enabled()
        mobile.fill(saved_mobile)
        expect(p.locator("[data-act=save]")).to_be_disabled()

    def test_add_and_save_reuses_the_save_snapshot(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.click("[data-t=chat]")
        p.fill("[data-b=chat]", "Check the total")
        self.count_snapshots(p)
        p.click("[data-act=add-save-chat]")
        expect(p.locator(".stt")).to_contain_text("Saved to")
        self.assertLessEqual(p.evaluate("snapshots"), 2)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"]["chat"], ["Check the total"])

    def test_the_field_in_use_keeps_the_caret_when_the_panel_is_written_again(self):
        p = self.open(viewport={"width": 1200, "height": 900})
        p.evaluate("""() => {
            window.pageKeys = '';
            addEventListener('keydown', e => { pageKeys += e.key; });
        }""")
        p.click("[data-k=pay]")

        def page_event():
            p.evaluate("document.querySelector('h1').click()")
            # The panel waits for the handlers of the page before it reads the result.
            p.wait_for_timeout(150)

        def save():
            p.keyboard.press("Control+s")
            expect(p.locator(".stt")).to_contain_text("Saved to")

        def resize():
            p.set_viewport_size({"width": 700, "height": 900})
            expect(p.locator(".dev")).to_contain_text("700px")

        for selector in ("[data-f=description]", "[data-f=label]"):
            box = p.locator(selector)
            for action in (page_event, save, resize):
                with self.subTest(selector=selector, action=action.__name__):
                    p.set_viewport_size({"width": 1200, "height": 900})
                    box.fill("before after")
                    for _ in " after":
                        box.press("ArrowLeft")
                    old = box.element_handle()
                    action()
                    # Without a new element the caret would stay in place by itself.
                    self.assertFalse(old.evaluate("element => element.isConnected"))
                    expect(box).to_be_focused()
                    p.keyboard.type(" and")
                    expect(box).to_have_value("before and after")
        self.assertEqual(p.evaluate("pageKeys"), "")

    def test_the_keyboard_stays_in_the_panel_when_its_buttons_write_it_again(self):
        p = self.open()
        p.evaluate("""() => {
            window.pageKeys = '';
            addEventListener('keydown', e => { pageKeys += e.key; });
        }""")
        p.locator("[data-k=pay]").press("Enter")
        p.locator("[data-act=tab][data-t=rules]").press("Enter")
        expect(p.locator("[data-act=tab][data-t=rules]")).to_be_focused()
        p.locator("[data-act=del-rule]").last.press("Enter")
        expect(p.locator("[data-act=del-rule]")).to_have_count(1)
        # The next Tab continues inside the panel even without the button that had the focus.
        expect(p.locator(".body")).to_be_focused()
        p.keyboard.press("Tab")
        expect(p.locator(".eh [data-act=list]")).to_be_focused()
        self.assertEqual(p.evaluate("pageKeys"), "")

    def test_pending_changes_stay_open_while_they_are_verified(self):
        doc = read_spec(self.page_file)
        doc["elements"]["pay"]["before"] = {"description": "Old", "devices": {"mobile": "Narrow"}}
        write_spec(self.page_file, doc)
        p = self.open()
        p.click("[data-k=pay]")
        p.click(".changes summary")
        old = p.locator(".changes").element_handle()
        p.evaluate("document.querySelector('h1').click()")
        p.wait_for_function("element => !element.isConnected", arg=old)
        for left in (1, 0):
            p.locator("[data-act=done-change]").first.click(timeout=1000)
            expect(p.locator("[data-act=done-change]")).to_have_count(left)

    def test_a_page_event_keeps_the_breakpoint_in_use(self):
        p = self.open()
        p.click("[data-act=edit-widths]")
        tablet = p.locator("[data-width=tablet]")
        tablet.fill("60")
        old = tablet.element_handle()
        p.evaluate("document.querySelector('h1').click()")
        p.wait_for_function("element => !element.isConnected", arg=old)
        expect(tablet).to_be_focused()
        expect(tablet).to_have_value("60")

    def test_save_serializes_the_page_only_for_the_write_and_concurrent_edit_check(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "New description")
        self.count_snapshots(p)
        self.save(p)
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertLessEqual(p.evaluate("snapshots"), 2)

    def test_an_edit_during_save_keeps_the_initial_and_current_values(self):
        p = self.open()
        p.click("[data-k=pay]")
        original = p.input_value("[data-f=description]")
        p.fill("[data-f=description]", "First")
        held = self.hold_request(p, "save")
        p.fill("[data-f=description]", "Latest")
        held.continue_()
        expect(p.locator(".stt")).to_contain_text("New edits")
        expect(p.locator("[data-f=description]")).to_have_value("Latest")
        self.assertNotIn("First", p.evaluate("UISpec.prompt()"))
        self.save(p)
        saved = read_spec(self.page_file)
        self.assertEqual(saved["elements"]["pay"]["before"], {"description": original})
        self.assertEqual(saved["elements"]["pay"]["description"], "Latest")

    def test_clean_preserves_other_tasks_and_prevents_a_stale_panel_from_restoring_work(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.fill("[data-f=description]", "New description")
        p.click("[data-t=chat]")
        for task in ("Completed", "Keep this"):
            p.fill("[data-b=chat]", task)
            p.click("[data-act=add-chat]")
        self.save(p)
        revision = ui.revision_of(self.page_file.read_bytes())
        options = ["clean", "--dir", str(self.specs), "--page", "/with-script.html", "--element", "pay"]
        with contextlib.redirect_stdout(None):
            code = ui.main([*options, "--revision", revision, "--field", "description", "--message", "1"])
        self.assertEqual(code, 0)
        cleaned = read_spec(self.page_file)
        item = cleaned["elements"]["pay"]
        self.assertEqual(item["description"], "New description")
        self.assertNotIn("before", item)
        self.assertEqual(item["chat"], ["Keep this"])
        p.fill("[data-f=label]", "Stale edit")
        self.save(p, "Not saved")
        self.assertEqual(read_spec(self.page_file), cleaned)
        p.once("dialog", lambda dialog: dialog.accept())
        self.reload(p)
        self.assertEqual(p.evaluate("UISpec.data"), cleaned)
        expect(p.locator("[data-k=pay] .w")).to_have_text("1 pending")
        self.assertIn("- [ ] Keep this", p.evaluate("UISpec.prompt()"))

    def test_stale_tab_keeps_unsaved_changes(self):
        first, second = self.open(), self.open()
        for page, label in ((first, "New name"), (second, "Draft")):
            page.click("[data-k=pay]")
            page.fill("[data-f=label]", label)
            if page == second:
                page.fill("[data-f=description]", "A pending edit")
            page.click("[data-act=save]")
            expect(page.locator(".stt")).to_contain_text("Saved to" if page == first else "Not saved")
        expect(second.locator("[data-act=save]")).to_be_enabled()
        self.assertEqual(second.input_value("[data-f=label]"), "Draft")
        self.assertNotIn("before", second.evaluate("UISpec.data.elements.pay"))
        self.assertIn("A pending edit", second.evaluate("UISpec.prompt()"))
        self.assertNotIn("before:", self.page_file.read_text())
        self.assertIn("New name", self.page_file.read_text())

    def test_delayed_read_does_not_replace_edits(self):
        p = self.open()
        p.click("[data-k=pay]")
        held = self.hold_request(p, "reload")
        p.fill("[data-f=label]", "Keep this change")
        held.continue_()
        p.evaluate("UISpec.ready")
        self.assertEqual(p.input_value("[data-f=label]"), "Keep this change")
        expect(p.locator("[data-act=save]")).to_be_enabled()

    def test_a_good_read_unblocks_the_edits_made_after_a_failed_one(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.route(PAGE_REQUESTS, lambda route: route.fulfill(status=500, json={"error": "Busy"}), times=1)
        self.reload(p)
        self.assertIn("Busy", p.evaluate("UISpec.error"))
        held = self.hold_request(p, "reload")
        p.fill("[data-f=label]", "Keep this change")
        held.continue_()
        p.evaluate("UISpec.ready")
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.save(p)
        self.assertEqual(read_spec(self.page_file)["elements"]["pay"]["label"], "Keep this change")

    def test_delayed_read_does_not_replace_unsubmitted_draft(self):
        p = self.open()
        p.click("[data-k=pay]")
        p.click("[data-t=chat]")
        held = self.hold_request(p, "reload")
        p.fill("[data-b=chat]", "Unsubmitted")
        held.continue_()
        p.evaluate("UISpec.ready")
        expect(p.locator("[data-b=chat]")).to_have_value("Unsubmitted")
        p.once("dialog", lambda dialog: dialog.dismiss())
        p.click("[data-act=reload]")
        expect(p.locator("[data-b=chat]")).to_have_value("Unsubmitted")

    def test_corrupt_local_document_disables_save(self):
        p = self.open("/")
        p.evaluate("localStorage.setItem('uispec:v1:@global', '{')")
        p.click("[data-act=reload]")
        self.assertIn("@global", p.evaluate("UISpec.error"))
        self.assertIn("Incomplete context", p.evaluate("UISpec.prompt()"))
        expect(p.locator("[data-act=save]")).to_be_disabled()
        self.assertEqual(p.evaluate("localStorage.getItem('uispec:v1:@global')"), "{")
        p.evaluate("localStorage.removeItem('uispec:v1:@global')")
        p.click("[data-act=reload]")
        self.assertIsNone(p.evaluate("UISpec.error"))

    def test_route_changes_and_read_failure_without_panel(self):
        p = self.open(panel=False)
        p.evaluate("history.pushState(null, '', '/tabs.html')")
        p.evaluate("UISpec.ready")
        self.assertEqual(p.evaluate("UISpec.data.page"), "/tabs.html")
        self.project_file.write_text("version: [")
        p.reload()
        p.evaluate("UISpec.ready")
        self.assertIn("Incomplete context", p.evaluate("UISpec.prompt()"))
        self.assertIn("@global.yaml", p.evaluate("UISpec.error"))

    def test_stale_response_cannot_restore_an_old_route(self):
        p = self.open()
        held = self.hold_request(p, "reload")
        p.evaluate("""() => {
            window.oldRead = UISpec.ready;
            history.pushState(null, '', '/tabs.html');
            dispatchEvent(new PopStateEvent('popstate'));
        }""")
        p.evaluate("UISpec.ready")
        held.continue_()
        p.evaluate("window.oldRead")
        self.assertEqual(p.evaluate("UISpec.data.page"), "/tabs.html")
        self.assertIn("tabs_html.yaml", p.evaluate("UISpec.prompt()"))

    def test_browser_only_save_detects_other_tab_writes_and_keeps_draft(self):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        tabs = [context.new_page(), context.new_page()]
        for p in tabs:
            p.goto(self.base + "/")
            p.add_script_tag(path=str(ui.OVERLAY))
            p.evaluate("UISpec.open()")
            self.inspect(p, "#pay")
        first, second = tabs
        first.fill("[data-f=description]", "First tab")
        self.save(first, "Saved in this browser")
        second.fill("[data-f=description]", "Second tab")
        second.click("[data-act=save]")
        self.assertIn("Not saved", second.locator(".stt").inner_text())
        self.assertEqual(second.input_value("[data-f=description]"), "Second tab")
        expect(second.locator("[data-act=save]")).to_be_enabled()
        self.assertEqual(
            first.evaluate("JSON.parse(localStorage['uispec:v1:/']).elements.pay.description"),
            "First tab",
        )
        second.once("dialog", lambda dialog: dialog.accept())
        second.click("[data-act=reload]")
        second.click("[data-k=pay]")
        expect(second.locator("[data-f=description]")).to_have_value("First tab")
        second.fill("[data-f=description]", "Reconciled")
        self.save(second, "Saved in this browser")
        first.evaluate("localStorage.removeItem('uispec:v1:/')")
        second.fill("[data-f=description]", "After deletion")
        self.save(second, "Browser copy changed")
        self.assertIsNone(first.evaluate("localStorage.getItem('uispec:v1:/')"))

    def test_local_page_validation_matches_the_cli_and_recovers(self):
        p = self.open("/")
        for page in ("checkout", "/bad\x01path", "/" + "á" * 100):
            with self.subTest(page=page):
                self.assertFalse(ui.valid_page(page))
                p.evaluate(
                    """page => {
                    let meta = document.querySelector('meta[name=ui-spec-page]');
                    if (!meta) {
                        meta = document.createElement('meta');
                        meta.name = 'ui-spec-page';
                        document.head.appendChild(meta);
                    }
                    meta.content = page;
                    return UISpec.ready;
                }""",
                    page,
                )
                self.assertIn("200", p.evaluate("UISpec.error") or "")
                expect(p.locator("[data-act=inspect]")).to_be_disabled()
                expect(p.locator("[data-act=save]")).to_be_disabled()
        valid = "/a" + "á" * 99
        self.assertEqual(len(valid.encode()), ui.PAGE_LIMIT)
        p.evaluate(
            """page => {
            document.querySelector('meta[name=ui-spec-page]').content = page;
            return UISpec.ready;
        }""",
            valid,
        )
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.inspect(p, "#pay")
        p.fill("[data-f=label]", "Pay")
        self.save(p, "Saved in this browser")
        self.assertEqual(ui.parse_yaml(p.evaluate("UISpec.yaml()"))["page"], valid)

    def test_initial_pending_count_when_loaded_after_the_page(self):
        p = self.new_page()
        p.goto(self.base + "/")
        p.evaluate("""() => localStorage.setItem('uispec:v1:/', JSON.stringify({
            version: 1, page: '/', elements: {pay: {selector: '#pay', chat: ['Charge once']}}
        }))""")
        p.add_script_tag(path=str(ui.OVERLAY))
        p.evaluate("UISpec.ready")
        self.assertEqual(p.locator(".fab-n").text_content(), "1")

    def test_save_status_tracks_edits_and_reverts(self):
        p = self.open()
        p.click("[data-k=pay]")
        description = p.locator("[data-f=description]")
        description.fill("First")
        self.save(p)
        description.fill("Second")
        self.assertEqual(p.locator(".stt").inner_text(), "Unsaved changes")
        expect(description).to_be_focused()
        description.fill("First")
        expect(p.locator("[data-act=save]")).to_be_disabled()
        expect(p.locator(".stt")).to_be_empty()
        p.click("[data-t=devices]")
        p.click("[data-act=del-dev][data-d=mobile]")
        expect(p.locator(".stt")).to_have_text("Unsaved changes")

    def test_page_cannot_alias_project_and_recovers_on_navigation(self):
        shared = self.project_file
        before = shared.read_bytes()
        for path in ("/", "/with-script.html"):
            with self.subTest(path=path):
                p = self.open(path, config={"page": "@global"})
                self.assertIn("@global", p.evaluate("UISpec.error") or "")
                expect(p.locator("[data-act=save]")).to_be_disabled()
                expect(p.locator("[data-act=inspect]")).to_be_disabled()
                self.assertEqual(p.evaluate("UISpec.data.elements"), {})
                p.click("[data-act=scope][data-scope=page]")
                p.keyboard.press("Control+s")
                self.assertEqual(shared.read_bytes(), before)

        p = self.open()
        p.evaluate("""() => {
            const meta = document.createElement('meta');
            meta.name = 'ui-spec-page';
            meta.content = '@global';
            document.head.appendChild(meta);
            return UISpec.ready;
        }""")
        self.assertIn("@global", p.evaluate("UISpec.error") or "")
        p.evaluate("document.querySelector('meta[name=ui-spec-page]').remove(); UISpec.ready")
        self.assertIsNone(p.evaluate("UISpec.error"))
        self.assertEqual(p.evaluate("UISpec.data.elements.pay.selector"), "#pay")

    def test_failed_local_write_keeps_dirty_state(self):
        p = self.open("/")
        self.inspect(p, "#pay")
        p.fill("[data-f=label]", "Draft")
        p.evaluate("() => {Storage.prototype.setItem = () => { throw Error('quota'); };}")
        self.save(p, "Not saved: quota")
        p.fill("[data-f=label]", "Updated draft")
        expect(p.locator(".stt")).to_contain_text("Not saved: quota")
        expect(p.locator("[data-act=save]")).to_be_enabled()

    def test_whitespace_identifiers_do_not_break_selection(self):
        p = self.open()
        errors = []
        p.on("pageerror", lambda err: errors.append(str(err)))
        p.evaluate("""() => {
            for (const [attr, label] of [['id', 'Blank id'], ['data-ui-id', 'Blank ui id']]) {
                const b = document.createElement('button');
                b.type = 'button';
                b.setAttribute(attr, ' ');
                b.textContent = label;
                document.body.append(b);
            }
        }""")
        for label, expected in (("Blank id", r"#\ "), ("Blank ui id", r'[data-ui-id="\ "]')):
            with self.subTest(label=label):
                p.click("[data-act=inspect]")
                p.get_by_role("button", name=label).click()
                expect(p.locator(".es")).to_have_text(expected)
                p.fill("[data-f=label]", label)
                self.save(p)
        self.assertEqual(errors, [])
        doc = read_spec(self.page_file)
        self.assertEqual(doc["elements"][r"#\ "]["label"], "Blank id")
        self.assertEqual(doc["elements"][r'[data-ui-id="\ "]']["label"], "Blank ui id")


if __name__ == "__main__":
    unittest.main()
