"""Run from the repository root with Selenium and Chrome installed."""
import os
import re
import sys
import tempfile
import threading
from collections.abc import Callable
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as conditions
from selenium.webdriver.support.ui import Select, WebDriverWait

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sim import demo_server as demo


def run() -> None:
    os.environ["SE_AVOID_STATS"]="true"
    with tempfile.TemporaryDirectory() as tmp:
        demo.DB_PATH = Path(tmp)/"qa.db"
        demo.OUTBOX = tmp
        demo.init_db()
        with ThreadingHTTPServer(("127.0.0.1",0),demo.Handler) as server, ExitStack() as cleanup:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            cleanup.callback(worker.join)
            cleanup.callback(server.shutdown)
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
                        assert browser.execute_script("""
                          return ['header','footer'].every(selector=>{
                            const box=document.querySelector(selector);
                            return box.scrollHeight<=box.clientHeight && box.scrollWidth<=box.clientWidth;
                          });
                        """), f"Account controls clipped at {width}px"
                        assert el("chart-wrapper").size["width"] >= 275
                        wait.until(lambda d: d.execute_script("""
                            const probe = document.createElement("canvas").getContext("2d",{willReadFrequently:true});
                            probe.drawImage(canvas,canvas.width-2,1,1,1,0,0,1,1);
                            return canvas.width===canvas.parentElement.clientWidth &&
                              probe.getImageData(0,0,1,1).data[3]===255
                        """))
                        click("[data-action=openOrderModal]")
                        assert browser.switch_to.active_element == el("modal-type")
                        el("modal-type").send_keys(Keys.TAB)
                        assert browser.switch_to.active_element == el("modal-volume")
                        el("modal-volume").send_keys(Keys.ESCAPE)
                        assert not el("order-modal").is_displayed()
                        assert browser.switch_to.active_element.get_attribute("data-action")=="openOrderModal"
                    assert el("open-positions-count").text=="0"
                    history = browser.execute_script("return series.get(timeframe)")
                    assert any(bar["open"]!=bar["close"] for bar in history)
                    original = browser.execute_script("return canvas.toDataURL()")
                    click("#ct-line")
                    assert browser.execute_script("return canvas.toDataURL()") != original
                    click("#ct-candle")
                    click("[data-action=setTimeframe-1m]")
                    assert browser.execute_script("return series.get(timeframe).at(-1).close")==history[-1]["close"]
                    assert browser.execute_script("return timeframe")==60
                    picker = Select(el("chart-timeframe"))
                    assert len(picker.options)==34
                    assert browser.execute_script("""
                        const leap = Date.UTC(2024,1,29,23,59,59)/1000;
                        return candleStart(leap,'1M')===Date.UTC(2024,1,1)/1000 &&
                          candleStart(leap+1,'1M')===leap+1 &&
                          candleStart(leap,604800)===Date.UTC(2024,1,26)/1000 &&
                          candleStart(leap,'1Y')===Date.UTC(2024,0,1)/1000 &&
                          Array.from(series).every(([frame,bars])=>
                            bars.length===100 && bars.at(-1).close===engine.lastPrice &&
                            bars.every((b,i)=>b.time===candleStart(b.time,frame) &&
                              (!i || bars[i-1].time===candleStart(b.time-1,frame)) &&
                              b.low<=Math.min(b.open,b.close) && b.high>=Math.max(b.open,b.close)));
                    """)
                    for key in ["30s","15m","4h","1D","1W","1M","3M","1Y"]:
                        picker.select_by_value(key)
                        assert browser.execute_script("return timeframe===frames.get(arguments[0])",key)
                        assert browser.execute_script("return canvas.toDataURL()") != original
                    click("[data-action=setTimeframe-1s]")
                    assert browser.execute_script("return series.get(timeframe)") == history
                    assert browser.execute_script("return chartMode") == "candle"
                    if name=="Alpha":
                        click("button[data-action^='quickTrade'][data-action*='BUY']")
                        wait.until(lambda d: el("open-positions-count").text=="1")
                        wait.until(lambda d: el("sync").text=="Saved")
                        browser.refresh()
                        wait.until(lambda d: el("open-positions-count").text=="1")
                    browser.execute_script("""
                      window.realFetch=window.fetch;
                      window.fetch=async () => { throw new TypeError('offline'); };
                    """)
                    old_screen = el("auth-screen")
                    click("button[data-action='logout']")
                    wait.until(lambda d: el("retry-logout").is_displayed())
                    browser.execute_script("window.fetch=window.realFetch")
                    el("retry-logout").click()
                    wait.until(conditions.staleness_of(old_screen))
                    wait.until(lambda d: el("auth-screen").is_displayed())
                wait.until(lambda d: el("auth-login-tab").is_enabled())
                el("forgot-link").send_keys(Keys.ENTER)
                el("forgot-email").send_keys("Alpha@example.test",Keys.ENTER)
                wait.until(lambda d: el("reset-code").is_displayed())
                def received_code() -> str:
                    for message in Path(tmp).glob("*.eml"):
                        code = re.search(r"code is ([0-9a-f]{32})", message.read_text("utf8"))
                        if code:
                            return code[1]
                    return ""
                el("reset-code").send_keys(wait.until(lambda d: received_code()))
                el("reset-password").send_keys("NewDemoSecret123")
                el("reset-confirm").send_keys("DifferentDemo123",Keys.ENTER)
                wait.until(lambda d: "match" in el("reset-error").text)
                assert browser.switch_to.active_element == el("reset-confirm")
                el("reset-confirm").clear()
                el("reset-confirm").send_keys("NewDemoSecret123",Keys.ENTER)
                wait.until(lambda d: "Password changed" in el("login-error").text)
                el("login-password").send_keys("NewDemoSecret123",Keys.ENTER)
                wait.until(lambda d: el("open-positions-count").text=="1")
                click("#positions-table-body button")
                browser.execute_script("document.getElementById('oct-lot').value='0.3'")
                click("button[data-action^='quickLimitFromDOM'][data-action*='BUY']")
                assert browser.execute_script("return account.pendingOrders[0].volume")==0.3
                el("tab-btn-orders").click()
                click("#orders-table-body button")
                assert browser.execute_script("return ![...engine.orders.keys()].some(id=>id.startsWith('lmt_'))")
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
                assert el("oct-ask-price").text=="—"
                assert el("bar-high").text=="69005.00"
                assert browser.execute_script("return document.getElementById('info-volume').textContent")=="0.5 lots"
                assert browser.execute_script("return document.querySelector('[data-action=quickTrade-BUY]').disabled")
                browser.execute_script("window.fetch=window.realFetch")
                el("retry-save").click()
                wait.until(lambda d: el("sync").text=="Saved")
                browser.execute_script("placeOrder('BUY','LIMIT',3,69004,68000,70000)")
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("history-trades-count").text=="1")
                assert browser.execute_script("""
                    const o=account.pendingOrders[0];
                    return [engine.lastPrice,account.positions.length,o && o.price,o && o.volume,
                            o && o.sl,o && o.tp,engine.tradeId];
                """)==[69005,1,69004,0.3,68000,70000,0]
                assert browser.execute_script("""
                    const snapshot = accountSnapshot();
                    const notify = window.alert;
                    let warning = '';
                    window.alert = message => {warning=message;};
                    try {
                      placeOrder('SELL','MARKET',1000);
                      return warning.includes('own pending order') && accountSnapshot()===snapshot && !engine.tradeId;
                    } finally { window.alert=notify; }
                """), "A market order matched its owner's pending order"
                browser.execute_script("cancelPending(account.pendingOrders[0].ticket)")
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
                assert browser.execute_script("""
                    const close = document.querySelector('#positions-table-body button');
                    const history = document.querySelector('#history-table-body tr');
                    close.focus();
                    engine.lastPrice += 1;
                    updateCandleWithTrade(engine.lastPrice,1,activeMarket);
                    renderAll();
                    const cells = close.closest("tr").cells;
                    return document.activeElement === close && cells[7].textContent===engine.lastPrice.toFixed(2) &&
                      cells[8].textContent==='$-450100.00' &&
                      history.isConnected;
                """), "A quote update lost keyboard focus or rebuilt unchanged history"
                assert browser.execute_script("""
                    for (let i=1;i<=8;i++) engine.processOrder('deep'+i,'SELL','LIMIT',1,70000+i);
                    renderAll();
                    return document.getElementById('dom-asks').textContent.includes('60001.00');
                """)
                symbols = ["BTCUSD","ETHUSD","XAUUSD","EURUSD","GBPUSD","USDJPY","US500","NAS100"]
                assert browser.execute_script("""
                    const listed = Array.from(chartSymbol.options,o=>o.value);
                    return listed.length===417 && new Set(listed).size===417 &&
                        listed.every((sym,i)=>markets.has(sym) && orderSymbol.options[i].value===sym);
                """)
                search = el("market-search")
                category = Select(el("market-group"))
                category.select_by_value("Stocks")
                search.send_keys("no-such-company")
                assert el("no-markets").is_displayed()
                search.clear()
                search.send_keys("India Reliance",Keys.ENTER)
                assert el("active-symbol-badge").get_attribute("value")=="RELIANCE.NS"
                assert "INR" in el("market-caption").text
                assert el("oct-ask-price").text=="1245.01"
                search.clear()
                search.send_keys(Keys.ESCAPE)
                category.select_by_value("")
                for query,expected in [("apple","AAPL"),("usd/inr","USDINR"),("brent","UKOIL"),
                                       ("nifty 50","NIFTY50"),("Solana","SOLUSD"),("SPY","SPY")]:
                    search.clear()
                    search.send_keys(query,Keys.ENTER)
                    assert el("active-symbol-badge").get_attribute("value")==expected
                search.send_keys(Keys.CONTROL,"a",Keys.BACKSPACE)
                assert el("market-count").text=="417 / 417"
                first = browser.find_element(By.CSS_SELECTOR,"[data-symbol=BTCUSD] button")
                first.send_keys(Keys.ARROW_DOWN)
                assert browser.switch_to.active_element.text.startswith("ETHUSD")
                for symbol in symbols:
                    click(f"tr[data-symbol='{symbol}'] button")
                    assert el("active-symbol-badge").get_attribute("value")==symbol
                    assert el("depth-symbol").text==symbol
                    assert symbol in str(el("chart-canvas").get_attribute("aria-label"))
                    assert browser.execute_script("""
                        const row=document.querySelector('#market-watch-body .selected');
                        return row.dataset.symbol===arguments[0] && engine===markets.get(arguments[0]).engine &&
                            row.cells[2].textContent===document.getElementById('oct-ask-price').textContent &&
                            series.get(timeframe).at(-1).close===engine.lastPrice;
                    """,symbol)
                Select(el("active-symbol-badge")).select_by_value("ETHUSD")
                click("[data-action=openOrderModal]")
                assert el("modal-sym").get_attribute("value")=="ETHUSD"
                el("modal-sl").send_keys("2500")
                Select(el("modal-sym")).select_by_value("EURUSD")
                assert not el("modal-sl").get_attribute("value")
                Select(el("modal-type")).select_by_value("LIMIT")
                assert el("modal-price").get_attribute("step")=="0.0001"
                el("modal-price").clear()
                el("modal-price").send_keys("1.0801")
                el("modal-sl").send_keys("1.0750")
                el("modal-tp").send_keys("1.0900")
                click("[data-action=submitModalOrder-BUY]")
                assert browser.execute_script("return account.pendingOrders.map(o=>[o.sym,o.price,o.sl,o.tp])")==[
                    ["EURUSD",10801,10750,10900]]
                # A 0.1-lot order fits inside even the smallest seeded quote.
                el("oct-lot").clear()
                el("oct-lot").send_keys("0.1")
                assert el("oct-ask-price").text=="1.0846"
                click("[data-action=quickTrade-BUY]")
                assert el("open-positions-count").text=="4"
                Select(el("active-symbol-badge")).select_by_value("XAUUSD")
                click("[data-action=quickTrade-SELL]")
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("open-positions-count").text=="5")
                assert el("active-symbol-badge").get_attribute("value")=="XAUUSD"
                assert browser.execute_script("return account.positions[3].qty")==1
                assert browser.execute_script("return account.positions[3].openPrice")==10846
                assert browser.execute_script("""
                    const positions=account.positions;
                    return positions[3].sym==='EURUSD' && positions[4].sym==='XAUUSD' &&
                        markets.get('EURUSD').engine.orders.has(account.pendingOrders[0].id) &&
                        !engine.orders.has(account.pendingOrders[0].id) &&
                        document.querySelectorAll('#positions-table-body tr')[3].cells[7].textContent==='1.0846';
                """)
                el("tab-btn-orders").click()
                assert "1.0801" in el("orders-table-body").text and "EURUSD" in el("orders-table-body").text
                click("#orders-table-body button")
                assert browser.execute_script("return ![...markets.get('EURUSD').engine.orders.keys()].some(id=>id.startsWith('lmt_'))")
                el("tab-btn-trade").click()
                click("#positions-table-body tr:nth-child(4) button")
                assert browser.execute_script("return [account.closedHistory[0].sym,account.closedHistory[0].closePrice]")==["EURUSD",10846]
                Select(el("active-symbol-badge")).select_by_value("BTCUSD")
                wait.until(lambda d: el("sync").text=="Saved")
                print("417-symbol catalog, search, eight legacy instruments, FX orders, switching, persistence, cross-market close and cancel passed",flush=True)
                assert browser.execute_script("""
                    const fx = {sym:'EURUSD',type:'BUY',volume:1,openPrice:10845};
                    return profitAt(fx,10846)===10 && profitAt({...fx,type:'SELL'},10846)===-10 &&
                        profitAt({...fx,sym:'USDJPY',openPrice:15284},15285)===6.54;
                """)
                Select(el("active-symbol-badge")).select_by_value("RELIANCE.NS")
                el("oct-lot").clear()
                el("oct-lot").send_keys("0.1")
                click("[data-action=quickTrade-BUY]")
                click("[data-action=quickLimitFromDOM-SELL]")
                wait.until(lambda d: el("sync").text=="Saved")
                browser.refresh()
                wait.until(lambda d: el("pending-orders-count").text=="1")
                assert el("active-symbol-badge").get_attribute("value")=="RELIANCE.NS"
                assert browser.execute_script("""
                    return account.positions.at(-1).sym==='RELIANCE.NS' &&
                        account.pendingOrders[0].sym==='RELIANCE.NS' &&
                        engine.orders.has(account.pendingOrders[0].id) &&
                        Object.keys(marketPrices).length===417;
                """)
                before = browser.execute_script("return engine.seq")
                click("#btn-toggle-algo")
                wait.until(lambda d: d.execute_script("return engine.seq") >= before+3)
                click("#btn-toggle-algo")
                assert browser.execute_script("return autoTradeInterval===null")
                wait.until(lambda d: el("sync").text=="Saved")
                read_logs: Callable[[str], list[dict[str, object]]] = browser.get_log
                logs = read_logs("browser")
                assert not logs,logs
                print("Chrome journeys passed, zero console entries")

if __name__=="__main__":
    run()
