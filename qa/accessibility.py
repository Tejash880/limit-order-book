"""Run from the repository root with Selenium and Chrome installed."""

import os
import sys
import tempfile
import threading
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim import demo_server as demo


def run() -> None:
    os.environ["SE_AVOID_STATS"] = "true"
    with tempfile.TemporaryDirectory() as tmp:
        demo.DB_PATH = Path(tmp) / "qa.db"
        demo.init_db()
        with (
            ThreadingHTTPServer(("127.0.0.1", 0), demo.Handler) as server,
            ExitStack() as cleanup,
        ):
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            cleanup.callback(worker.join)
            cleanup.callback(server.shutdown)
            options = webdriver.ChromeOptions()
            options.add_argument("--headless=new")
            options.add_argument("--disable-background-networking")
            options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
            with webdriver.Chrome(options=options) as browser:
                wait = WebDriverWait(
                    browser, 15, ignored_exceptions=(StaleElementReferenceException,)
                )

                def el(key: str) -> webdriver.remote.webelement.WebElement:
                    return browser.find_element(By.ID, key)

                def click(selector: str) -> None:
                    browser.find_element(By.CSS_SELECTOR, selector).click()

                def layout() -> None:
                    assert browser.execute_script(
                        "return document.documentElement.scrollWidth <= innerWidth"
                    )

                browser.get(f"http://127.0.0.1:{server.server_port}/")
                import json

                browser.execute_script(Path(sys.argv[1]).read_text("utf8"))
                problems: list[object] = []

                def scan(page: str) -> None:
                    for width in (320, 768, 1440):
                        browser.execute_cdp_cmd(
                            "Emulation.setDeviceMetricsOverride",
                            {
                                "width": width,
                                "height": 810,
                                "deviceScaleFactor": 1,
                                "mobile": False,
                            },
                        )
                        layout()
                        result = browser.execute_async_script("""
                          const done=arguments[0];
                          axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}})
                           .then(x=>done({passes:x.passes.length,review:x.incomplete.map(v=>v.id),
                             errors:x.violations.map(v=>[v.id,v.nodes.map(n=>[n.target,n.failureSummary])])}))
                           .catch(e=>done({exception:String(e)}));
                        """)
                        assert "exception" not in result, result
                        print(page, width, json.dumps(result), flush=True)
                        problems.extend(result["errors"])

                wait.until(lambda d: el("auth-login-tab").is_enabled())
                scan("login")
                el("forgot-link").click()
                scan("forgot")
                el("have-code").click()
                scan("reset")
                el("auth-register-tab").click()
                scan("signup")
                for key, value in [
                    ("first", "Ari"),
                    ("last", "Test"),
                    ("email", "axe@example.test"),
                    ("password", "OnlyDemo12345"),
                ]:
                    el("reg-" + key).send_keys(value)
                el("reg-agree").click()
                click("#register-form button")
                wait.until(lambda d: el("account-label").text.startswith("Ari"))
                scan("trading")
                click("[data-action=openOrderModal]")
                scan("modal")
                el("modal-type").send_keys(Keys.ESCAPE)
                click("[data-action=quickTrade-BUY]")
                scan("position")
                click("#positions-table-body button")
                el("tab-btn-history").click()
                scan("history")
                click("[data-action=quickLimitFromDOM-BUY]")
                el("tab-btn-orders").click()
                scan("orders")
                el("tab-btn-journal").click()
                scan("journal")
                assert not problems, len(problems)


if __name__ == "__main__":
    run()
