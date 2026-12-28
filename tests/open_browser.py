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


class Browser(unittest.TestCase):
    def setUp(self):
        self.specs = Path(self.enterContext(tempfile.TemporaryDirectory())) / "ui-spec"

    def launch(self, panel):
        site, pattern = ui.browser_target(SITE)
        settings = {"site": site, "panel": panel, "exclude": ["/private"]}
        session = ui.browser_session(self.specs, pattern, settings)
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

    def test_open_panel_after_client_side_login(self):
        self.launch("open")
        self.page.goto(SITE + "/login")
        expect(self.page.locator("#uispec-host")).to_have_count(0)
        self.page.evaluate("history.pushState({}, '', '/dashboard')")
        expect(self.page.locator(".panel")).to_be_visible()
        expect(self.page.locator(".pg")).to_have_text("/dashboard")
        expect(self.page.locator("[data-act=inspect]")).to_be_enabled()
        expect(self.page.locator(".stt")).to_contain_text("ui-spec/dashboard.yaml")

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
