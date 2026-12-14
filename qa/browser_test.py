"""Run from the repository root with Selenium and Chrome installed."""
import sys
import tempfile
import threading
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as conditions
from selenium.webdriver.support.ui import WebDriverWait

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sim import demo_server as demo


def run() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        demo.DB_PATH = Path(tmp)/"qa.db"
        demo.init_db()
        with ThreadingHTTPServer(("127.0.0.1",0),demo.Handler) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            options=webdriver.ChromeOptions()
            options.add_argument("--headless=new")
            options.add_argument("--disable-background-networking")
            options.set_capability("goog:loggingPrefs",{"browser":"ALL"})
            with webdriver.Chrome(options=options) as browser:
                wait=WebDriverWait(browser,8,ignored_exceptions=(StaleElementReferenceException,))
                def el(key:str) -> webdriver.remote.webelement.WebElement:
                    return browser.find_element(By.ID,key)
                def click(selector:str) -> None:
                    browser.find_element(By.CSS_SELECTOR,selector).click()
                def layout() -> None:
                    assert browser.execute_script("return document.documentElement.scrollWidth <= innerWidth")
                browser.get(f"http://127.0.0.1:{server.server_port}/")
                for width in (320,768,1440):
                    browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",{"width":width,"height":810,"deviceScaleFactor":1,"mobile":False})
                    wait.until(lambda d: el("auth-register-tab").is_enabled())
                    el("auth-register-tab").click()
                    layout()
                    el("auth-login-tab").click()
                    layout()
                for name in ("Alpha","Beta"):
                    wait.until(lambda d: el("auth-register-tab").is_enabled() and el("auth-screen").is_displayed())
                    el("auth-register-tab").click()
                    for field,value in zip(("first","last","email","password"),(name,"Test",name+"@example.test","OnlyDemo12345"),strict=True):
                        el("reg-"+field).send_keys(value)
                    el("reg-agree").click()
                    click("#register-form button")
                    wait.until(conditions.text_to_be_present_in_element((By.ID,"account-label"),name))
                    for width in (320,768,1440):
                        browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",{"width":width,"height":810,"deviceScaleFactor":1,"mobile":False})
                        layout()
                        assert el("chart-wrapper").size["width"] >= 275
                        click("[data-action=openOrderModal]")
                        assert browser.switch_to.active_element == el("modal-type")
                        el("modal-type").send_keys(Keys.TAB)
                        assert browser.switch_to.active_element == el("modal-volume")
                        el("modal-volume").send_keys(Keys.ESCAPE)
                        assert not el("order-modal").is_displayed()
                        assert browser.switch_to.active_element.get_attribute("data-action")=="openOrderModal"
                    assert el("open-positions-count").text=="0"
                    if name=="Alpha":
                        click("button[data-action^='quickTrade'][data-action*='BUY']")
                        wait.until(lambda d: el("open-positions-count").text=="1")
                        wait.until(lambda d: el("sync").text=="Saved")
                        browser.refresh()
                        wait.until(lambda d: el("open-positions-count").text=="1")
                    click("button[data-action='logout']")
                    wait.until(lambda d: el("auth-screen").is_displayed())
                wait.until(lambda d: el("auth-login-tab").is_enabled())
                el("login-email").send_keys("Alpha@example.test")
                el("login-password").send_keys("OnlyDemo12345",Keys.ENTER)
                wait.until(lambda d: el("open-positions-count").text=="1")
                click("#positions-table-body button")
                click("button[data-action^='quickLimitFromDOM'][data-action*='BUY']")
                el("tab-btn-orders").click()
                click("#orders-table-body button")
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("history-trades-count").text=="1")
                assert el("pending-orders-count").text=="0"
                assert not el("save-error").is_displayed()
                browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride",{"width":320,"height":700,"deviceScaleFactor":1,"mobile":False})
                browser.execute_script("""
                  window.realFetch = window.fetch;
                  window.calls = 0;
                  window.fetch = async (...args) => {
                    window.calls++;
                    if (window.calls===1) await realFetch(...args);
                    throw new TypeError('synthetic disconnect');
                  };
                  engine.asks.clear();
                  engine.processOrder('fixture1','SELL','LIMIT',2,69000);
                  engine.processOrder('fixture2','SELL','LIMIT',3,69005);
                  document.getElementById('oct-lot').value='2';
                """)
                click("[data-action=quickTrade-BUY]")
                wait.until(lambda d: el("retry-save").is_displayed())
                assert browser.execute_script("return window.calls")==3
                browser.execute_script("window.fetch=window.realFetch")
                el("retry-save").click()
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("open-positions-count").text=="1")
                assert browser.execute_script("return [account.positions[0].qty,account.positions[0].openPrice]")==[5,69003]
                browser.execute_script("""
                  placeOrder('BUY','LIMIT',10,60000,59000,61000);
                  engine.bids = new Map([[60000,engine.bids.get(60000)]]);
                  settle(engine.processOrder('fixture3','SELL','MARKET',4).trades);
                  renderAll();
                """)
                assert browser.execute_script("return [account.pendingOrders[0].volume,account.positions[1].qty,account.positions[1].sl]")==[0.6,4,59000]
                browser.execute_script("settle(engine.processOrder('fixture4','SELL','MARKET',6).trades);renderAll()")
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("open-positions-count").text=="3")
                assert el("pending-orders-count").text=="0"
                assert browser.execute_script("return account.positions[2].qty")==6
                read_logs: Callable[[str], list[dict[str, object]]] = browser.get_log
                logs = read_logs("browser")
                assert not logs,logs
                print("Chrome journeys passed, zero console entries")
            server.shutdown()

if __name__=="__main__":
    run()
