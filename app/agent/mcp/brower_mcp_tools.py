import glob
import os
import re
import shutil
import sys
import time
import traceback

from bs4 import BeautifulSoup, Comment
from mcp.server.fastmcp import FastMCP
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

_DROP_TAGS = (
    "script",
    "style",
    "link",
    "meta",
    "symbol",
    "path",
    "canvas",
    "svg",
    "noscript",
)
_DISPLAY_NONE_RE = re.compile(r"display\s*:\s*none", re.IGNORECASE)
_RESULT_SELECTORS = ("#content_left", "#container", "#results")
_RESULT_ITEM_SELECTORS = (".c-container", ".result", "[srcid]")

mcp = FastMCP("brower_tools")

_DRIVER_NAME = "chromedriver.exe" if os.name == "nt" else "chromedriver"


def _chrome_binary() -> str | None:
    """CHROME_BIN / PATH / 各平台常见安装位置。找不到则交给 Selenium Manager。"""
    for key in ("CHROME_BIN", "CHROME_PATH"):
        explicit = os.getenv(key)
        if explicit and os.path.isfile(explicit):
            return explicit

    for name in (
        "google-chrome-stable",
        "google-chrome",
        "chrome",
        "chromium-browser",
        "chromium",
    ):
        found = shutil.which(name)
        if found:
            return found

    if sys.platform == "darwin":
        mac_bins = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        )
        for path in mac_bins:
            if os.path.isfile(path):
                return path

    if sys.platform == "win32":
        rel = ("Google", "Chrome", "Application", "chrome.exe")
        for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key)
            if not base:
                continue
            path = os.path.join(base, *rel)
            if os.path.isfile(path):
                return path
    return None


def _chromedriver_path() -> str | None:
    """优先环境变量和 PATH；否则用 Selenium 缓存。都没有则返回 None，走 Selenium Manager。"""
    explicit = os.getenv("CHROMEDRIVER_PATH")
    if explicit and os.path.isfile(explicit):
        return explicit

    found = shutil.which("chromedriver") or shutil.which(_DRIVER_NAME)
    if found:
        return found

    cache = os.path.join(os.path.expanduser("~"), ".cache", "selenium", "chromedriver")
    if os.path.isdir(cache):
        matches = glob.glob(os.path.join(cache, "**", _DRIVER_NAME), recursive=True)
        if matches:
            return max(matches, key=os.path.getmtime)
    return None


def _chrome() -> webdriver.Chrome:
    options = Options()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    chrome_bin = _chrome_binary()
    if chrome_bin:
        options.binary_location = chrome_bin

    driver_path = _chromedriver_path()
    service = Service(executable_path=driver_path) if driver_path else Service()
    return webdriver.Chrome(service=service, options=options)


def _submit_via_chat_ui(browser: webdriver.Chrome, query: str) -> None:
    """Current Baidu homepage uses chat search box."""
    box = WebDriverWait(browser, 15).until(
        EC.element_to_be_clickable((By.ID, "chat-textarea"))
    )
    box.click()
    box.clear()
    box.send_keys(query)

    submit = WebDriverWait(browser, 10).until(
        EC.element_to_be_clickable((By.ID, "chat-submit-button"))
    )
    submit.click()


def _submit_via_classic_ui(browser: webdriver.Chrome, query: str) -> None:
    """Fallback when classic #kw / #su are visible (or forced via JS)."""
    search_box = WebDriverWait(browser, 10).until(
        EC.presence_of_element_located((By.ID, "kw"))
    )
    # Classic inputs are often display:none under chat UI — use JS.
    browser.execute_script(
        """
        const input = arguments[0];
        const q = arguments[1];
        input.focus();
        input.value = q;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        const btn = document.getElementById('su');
        if (btn) { btn.click(); }
        else { input.form && input.form.submit(); }
        """,
        search_box,
        query,
    )


@mcp.tool(name="search_in_baidu", description="search query word in Baidu")
def search_in_baidu(query: str) -> str:
    """Open Baidu, search `query`, return result page HTML."""
    browser = None
    try:
        browser = _chrome()
        browser.get("https://www.baidu.com")

        chat_boxes = browser.find_elements(By.ID, "chat-textarea")
        use_chat = bool(chat_boxes) and chat_boxes[0].is_displayed()

        if use_chat:
            _submit_via_chat_ui(browser, query)
        else:
            _submit_via_classic_ui(browser, query)

        WebDriverWait(browser, 20).until(
            lambda d: "wd=" in d.current_url
            or bool(
                d.find_elements(
                    By.CSS_SELECTOR,
                    "#content_left, #results, #container, .result, .c-container",
                )
            )
            or (query[:8] in (d.title or ""))
        )
        time.sleep(5)
        return pretty_search_html(browser.page_source)
    except Exception as e:
        detail = "".join(traceback.format_exception_only(type(e), e)).strip()
        return f"Error searching in baidu: {detail or repr(e)}"
    finally:
        if browser is not None:
            browser.quit()


def pretty_search_html(html: str) -> str:
    """用 BeautifulSoup 抽出搜索结果并去掉无用标签/属性。"""
    soup = BeautifulSoup(html, "html.parser")

    results_root = None
    for selector in _RESULT_SELECTORS:
        node = soup.select_one(selector)
        if node:
            results_root = node
            break
    if results_root is None:
        items = []
        for selector in _RESULT_ITEM_SELECTORS:
            items.extend(soup.select(selector))
        if items:
            wrapper = soup.new_tag("div")
            wrapper["id"] = "search-results"
            for item in items:
                wrapper.append(item.extract())
            results_root = wrapper
        else:
            results_root = soup.body or soup

    for tag in results_root.find_all(_DROP_TAGS):
        tag.decompose()

    for tag in list(results_root.find_all(True)):
        style = tag.get("style", "")
        if isinstance(style, str) and _DISPLAY_NONE_RE.search(style):
            tag.decompose()

    for comment in results_root.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()

    for tag in [results_root, *results_root.find_all(True)]:
        if tag.name == "a":
            href = tag.get("href")
            if not href or href.startswith("javascript:") or href == "/":
                tag.unwrap()
            else:
                tag.attrs = {"href": href}
        else:
            tag.attrs = {}

    return results_root.prettify()


if __name__ == "__main__":
    # html = search_in_baidu("python")
    # if html.startswith("Error"):
    #     print(html)
    # else:
    #     cleaned = pretty_search_html(html)
    #     print(f"raw={len(html)} cleaned={len(cleaned)}")
    #     print(cleaned[:2000])
    mcp.run(transport="stdio")
