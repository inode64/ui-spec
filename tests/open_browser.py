"""Exercise the unpacked extension with full Chromium and simulated HTTPS pages."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

SCRIPT = Path(__file__).resolve().parents[1] / "skills/ui-spec/scripts/ui-spec.py"
module = importlib.util.spec_from_file_location("ui_spec", SCRIPT)
ui = importlib.util.module_from_spec(module)
module.loader.exec_module(ui)
SITE = "https://shop.example:8443"
LOCAL = "http://localhost:3000/start"


class Browser(unittest.TestCase):
    def setUp(self):
        self.specs = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ui-spec"

    def launch(self, panel, *browser, development=()):
        sites = {"browser": browser or [SITE], "development": development}
        settings = {"sites": sites, "panel": panel, "exclude": ["/private"]}
        session = ui.browser_session(self.specs, settings)
        extension, self.server = self.enterContext(session)
        pw = self.enterContext(sync_playwright())
        context = pw.chromium.launch_persistent_context(
            user_data_dir=extension.parent / "profile",
            executable_path=pw.chromium.executable_path,
            headless=True,
            chromium_sandbox=True,
            ignore_default_args=["--disable-extensions"],
            args=[f"--load-extension={extension}"],
        )
        self.addCleanup(context.close)
        self.page = context.pages[0]
        self.page.set_default_timeout(4000)
        self.menu = self.page.get_by_label("Site", exact=True)
        self.requests = []
        self.page.route("**/*", self.site)
        self.assertTrue(self.server.browser_ready.wait(timeout=5))

    def site(self, route):
        self.requests.append(route.request.url)
        route.fulfill(
            content_type="text/html",
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"},
            body=(
                '<h1 style="margin-top:130px" id="total">Total</h1>'
                '<form action="/orders/12"><input type="password"><button>Enter</button></form>'
            ),
        )

    def write_chat(self, text):
        self.page.click("[data-act=inspect]")
        self.page.click("#total")
        self.page.click("[data-t=chat]")
        self.page.fill("[data-b=chat]", text)

    def test_switch_between_the_configured_sites(self):
        self.launch("open", SITE + "/orders/1", development=[LOCAL])
        self.page.goto(SITE + "/orders/7")
        expect(self.menu.locator("option:checked")).to_have_text(SITE)
        for group, site in (("Browser", SITE + "/orders/1"), ("Development", LOCAL)):
            self.assertEqual(self.menu.locator(f"optgroup[label={group}] option").all_text_contents(), [site])
        expect(self.menu.locator("option:enabled")).to_have_count(2)
        self.menu.select_option(LOCAL)
        self.page.wait_for_url(LOCAL)
        expect(self.menu.locator("option:checked")).to_have_text("http://localhost:3000")
        self.write_chat("Add currency")
        self.page.click("[data-act=add-save-chat]")
        expect(self.page.locator(".stt")).to_contain_text("Saved to ui-spec/start.yaml")
        # The page can reach the menu, so it only chooses among the configured addresses.
        self.page.evaluate("""() => {
            const menu = document.getElementById('uispec-host').shadowRoot.querySelector('[aria-label=Site]');
            menu.options[1].value = 'https://other.example/';
            menu.selectedIndex = 1;
            menu.dispatchEvent(new Event('change'));
        }""")
        self.page.wait_for_url(SITE + "/orders/1")
        self.page.goto(LOCAL.replace("3000", "3001"))
        expect(self.page.locator("#uispec-host")).to_have_count(0)

    def test_equivalent_addresses_stay_in_the_live_group(self):
        live = "https://shop.example"
        self.launch("open", live, development=["https://SHOP.example:443/", LOCAL])
        self.page.goto(live + "/cart")
        expect(self.menu.locator("optgroup[label=Browser] option")).to_have_text([live])
        expect(self.menu.locator("optgroup[label=Development] option")).to_have_text([LOCAL])
        self.menu.select_option(LOCAL)
        self.page.wait_for_url(LOCAL)

    def test_unsaved_changes_can_keep_the_site(self):
        self.launch("open", SITE, development=[LOCAL])
        self.page.goto(SITE + "/cart")
        self.write_chat("Add currency")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.menu.select_option(LOCAL)
        expect(self.menu.locator("option:checked")).to_have_text(SITE)
        self.assertEqual(self.page.url, SITE + "/cart")
        expect(self.page.locator("[data-b=chat]")).to_have_value("Add currency")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.menu.select_option(LOCAL)
        self.page.wait_for_url(LOCAL)

    def test_arrows_on_the_closed_list_keep_the_site(self):
        # Without a development site there is a single group.
        self.launch("open", SITE + "/orders/1", LOCAL)
        self.page.goto(SITE + "/cart")
        self.assertEqual(self.menu.locator("optgroup").evaluate_all("all => all.map(g => g.label)"), ["Browser"])
        self.menu.focus()
        for key in ("ArrowDown", "End"):
            self.page.keyboard.press(key)
        expect(self.menu.locator("option:checked")).to_have_text(SITE)
        # The choice in the open list comes once the browser has handled the key.
        self.page.evaluate("new Promise(done => setTimeout(done))")
        self.menu.select_option(LOCAL)
        self.page.wait_for_url(LOCAL)
        self.assertNotIn(SITE + "/orders/1", self.requests)

    def test_open_panel_after_client_side_login(self):
        self.launch("open")
        self.page.goto(SITE + "/login")
        expect(self.page.locator("#uispec-host")).to_have_count(0)
        self.page.evaluate("history.pushState({}, '', '/dashboard')")
        expect(self.page.locator(".panel")).to_be_visible()
        expect(self.page.locator(".pg")).to_have_text("/dashboard")
        expect(self.page.locator("[data-act=inspect]")).to_be_enabled()
        expect(self.page.locator(".stt")).to_contain_text("ui-spec/dashboard.yaml")
        expect(self.menu).to_have_count(0)

    def open_component_dialog(self):
        self.page.evaluate("""() => {
            const root = document.body.appendChild(document.createElement('x-welcome')).attachShadow({mode: 'open'});
            root.append(document.createElement('dialog'));
            root.firstChild.showModal();
        }""")

    def test_the_panel_of_the_page_stays_the_only_one_inside_a_web_component(self):
        self.launch("open")
        self.page.goto(SITE + "/login")
        self.page.evaluate(ui.OVERLAY.read_text())
        self.page.evaluate("history.pushState({}, '', '/dashboard')")
        self.open_component_dialog()
        expect(self.page.locator("x-welcome #uispec-host")).to_have_count(1)
        self.page.evaluate("history.pushState({}, '', '/account')")
        self.page.click(".fab")
        expect(self.page.locator(".pg")).to_have_text("/account")
        expect(self.page.locator("#uispec-host")).to_have_count(1)

    def test_a_page_that_starts_with_the_dialog_of_a_web_component(self):
        self.launch("open")
        self.page.goto(SITE + "/login")
        self.open_component_dialog()
        self.page.evaluate("history.pushState({}, '', '/dashboard')")
        expect(self.page.locator("x-welcome #uispec-host")).to_have_count(1)
        self.page.click("[data-act=export]")
        self.page.evaluate("history.pushState({}, '', '/account')")
        expect(self.page.locator(".pg")).to_have_text("/account")
        self.page.evaluate("history.pushState({}, '', '/login')")
        expect(self.page.locator("#uispec-host")).to_be_hidden()

    def test_login_save_reload_and_origin(self):
        self.launch("collapsed")
        page = self.page
        for url in (
            SITE + "/private/data",
            "https://shop.example/orders",
            "https://other.example/",
            SITE + "/ui/login",
        ):
            page.goto(url)
            expect(page.locator("#uispec-host")).to_have_count(0)
        page.fill("input", "demo")
        page.click("button")
        expect(page.locator(".fab")).to_be_visible()
        self.assertTrue(page.evaluate("window.UISpec === undefined && window.uiSpecBrowser === undefined"))
        page.keyboard.press("Alt+Shift+s")
        expect(page.locator(".pg")).to_have_text("/orders/:id")
        page.click("[data-act=inspect]")
        page.click("#total")
        page.click("[data-t=chat]")
        page.fill("[data-b=chat]", "Add currency")
        page.click("[data-act=add-save-chat]")
        expect(page.locator(".stt")).to_contain_text("Saved to ui-spec/orders_id.yaml")
        doc = ui.parse_yaml((self.specs / "orders_id.yaml").read_text())
        self.assertEqual(doc["elements"]["total"]["chat"], ["Add currency"])
        page.goto(SITE + "/orders/99")
        page.click(".fab")
        expect(page.locator(".panel")).to_contain_text("#total")
        page.evaluate("history.pushState({}, '', '/cart')")
        expect(page.locator(".pg")).to_have_text("/cart")
        page.evaluate("history.pushState({}, '', '/login')")
        expect(page.locator(".fab")).to_be_hidden()
        page.evaluate("history.pushState({}, '', '/account')")
        page.click(".fab")
        expect(page.locator(".pg")).to_have_text("/account")
        self.assertFalse(any("/ui-spec" in url for url in self.requests))
        self.assertEqual([p.name for p in self.specs.glob("*.yaml")], ["orders_id.yaml"])


if __name__ == "__main__":
    unittest.main()
