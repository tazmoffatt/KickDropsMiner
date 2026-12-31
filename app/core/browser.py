"""Browser automation and cookie management"""
import json
import os
import re
import shutil
import subprocess
try:
    import undetected_chromedriver as uc  # noqa: F401
except Exception:  # pragma: no cover
    uc = None
from utils.helpers import cookie_file_for_domain, CHROME_DATA_DIR


class CookieManager:
    """Manages browser cookies for authentication"""
    
    @staticmethod
    def save_cookies(driver, domain):
        """Save cookies from driver to file"""
        path = cookie_file_for_domain(domain)
        cookies = driver.get_cookies()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cookies, f, indent=2)
        return path

    @staticmethod
    def _cdp_cookies(cookies):
        """Convert Cookie-Editor entries to Chrome DevTools cookie params."""
        converted = []
        same_site = {"lax": "Lax", "strict": "Strict", "none": "None", "no_restriction": "None"}
        for cookie in cookies or []:
            if not isinstance(cookie, dict) or not cookie.get("name") or cookie.get("value") is None:
                continue
            item = {
                "name": cookie["name"],
                "value": cookie["value"],
                "domain": cookie.get("domain") or ".kick.com",
                "path": cookie.get("path") or "/",
                "secure": bool(cookie.get("secure", True)),
                "httpOnly": bool(cookie.get("httpOnly", False)),
            }
            expiry = cookie.get("expiry")
            if isinstance(expiry, (int, float)) and expiry > 0:
                item["expires"] = float(expiry)
            site = same_site.get(str(cookie.get("sameSite") or "").lower())
            if site:
                item["sameSite"] = site
            converted.append(item)
        return converted

    @staticmethod
    def load_cookies(driver, domain):
        """Load cookies via CDP before navigation so challenge cookies cannot stick."""
        path = cookie_file_for_domain(domain)
        if not os.path.exists(path):
            return False
        try:
            with open(path, "r", encoding="utf-8") as f:
                cookies = json.load(f)
        except Exception:
            return False
        converted = CookieManager._cdp_cookies(cookies)
        if not converted:
            return False
        try:
            driver.execute_cdp_cmd("Network.enable", {})
            driver.execute_cdp_cmd("Network.setCookies", {"cookies": converted})
            return True
        except Exception:
            for cookie in cookies:
                try:
                    if "expiry" in cookie and cookie["expiry"] is None:
                        del cookie["expiry"]
                    driver.add_cookie(cookie)
                except Exception:
                    pass
            return True

    @staticmethod
    def import_from_browser(domain: str) -> bool:
        """Attempts to import existing cookies from browsers (Chrome/Edge/Firefox)
        using browser_cookie3. Returns True if a file was written.
        """
        try:
            import browser_cookie3 as bc3  # type: ignore
        except Exception:
            return False

        try:
            cj = bc3.load(domain_name=domain)
        except Exception:
            cj = None

        if not cj:
            return False

        cookies = []
        try:
            for c in cj:
                if not getattr(c, "name", None):
                    continue
                cookie = {
                    "name": c.name,
                    "value": c.value,
                    "domain": getattr(c, "domain", domain) or domain,
                    "path": getattr(c, "path", "/") or "/",
                    "secure": bool(getattr(c, "secure", False)),
                }
                exp = getattr(c, "expires", None)
                if exp is not None:
                    try:
                        cookie["expiry"] = int(exp)
                    except Exception:
                        pass
                cookies.append(cookie)
        except Exception:
            return False

        if not cookies:
            return False

        path = cookie_file_for_domain(domain)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cookies, f, indent=2)
            return True
        except Exception:
            return False


def _chrome_executable_candidates():
    """Yield likely Chrome executables in preference order."""
    seen = set()
    candidates = []

    if os.name == "nt":
        for env_name in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
            base = os.environ.get(env_name)
            if base:
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))

    for command in ("chrome", "google-chrome", "chromium", "chromium-browser"):
        path = shutil.which(command)
        if path:
            candidates.append(path)

    for path in candidates:
        normalized = os.path.normcase(os.path.abspath(path))
        if normalized in seen:
            continue
        seen.add(normalized)
        if os.path.exists(path):
            yield path


def _parse_major_version(version_text):
    match = re.search(r"(\d+)\.", version_text or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def _chrome_version_from_registry():
    if os.name != "nt":
        return None

    try:
        import winreg
    except Exception:
        return None

    keys = (
        (winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Google\Chrome\BLBeacon"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Google\Chrome\BLBeacon"),
    )
    for root, key_name in keys:
        try:
            with winreg.OpenKey(root, key_name) as key:
                version, _ = winreg.QueryValueEx(key, "version")
                major = _parse_major_version(str(version))
                if major:
                    return major
        except Exception:
            continue
    return None


def _chrome_version_from_executable(path):
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [path, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
        )
    except Exception:
        return None

    return _parse_major_version((proc.stdout or "") + " " + (proc.stderr or ""))


def _detect_chrome():
    """Return (major_version, executable_path) for installed Chrome when possible."""
    executable = next(_chrome_executable_candidates(), None)

    if os.name == "nt":
        major = _chrome_version_from_registry()
        if major:
            return major, executable

    for path in ([executable] if executable else []):
        major = _chrome_version_from_executable(path)
        if major:
            return major, path

    return None, executable


def make_chrome_driver(
    headless=True,
    visible_width=1280,
    visible_height=800,
    driver_path=None,
    extension_path=None,
):
    """Create and configure a Chrome driver instance.

    Patched for Linux/Docker: plain Selenium with the distro Chromium +
    chromedriver, a per-instance profile directory, and the FlareSolverr
    User-Agent (required so its cf_clearance cookie is accepted).
    """
    import tempfile
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    opts = webdriver.ChromeOptions()
    if headless:
        opts.add_argument("--headless=new")
    else:
        opts.add_argument(f"--window-size={visible_width},{visible_height}")

    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--autoplay-policy=no-user-gesture-required")
    opts.add_argument("--log-level=3")
    opts.add_argument("--silent")
    # Keep the watch browser under tight RAM on crowded hosts: one renderer,
    # no site isolation, a small JS heap, and no images.
    opts.add_argument("--renderer-process-limit=1")
    opts.add_argument("--disable-site-isolation-trials")
    opts.add_argument(
        "--disable-features=IsolateOrigins,site-per-process,Translate,"
        "BackForwardCache,AcceptCHFrame,MediaRouter,OptimizationHints,"
        "CalculateNativeWinOcclusion,InterestFeedContentSuggestions"
    )
    opts.add_argument("--disable-extensions")
    opts.add_argument("--disable-component-update")
    opts.add_argument("--disable-default-apps")
    opts.add_argument("--disable-sync")
    opts.add_argument("--metrics-recording-only")
    opts.add_argument("--mute-audio")
    opts.add_argument("--js-flags=--max-old-space-size=128")
    opts.add_argument("--window-size=640,360")
    opts.add_argument("--blink-settings=imagesEnabled=false")

    user_data_dir = tempfile.mkdtemp(prefix="chrome_", dir=CHROME_DATA_DIR)
    opts.add_argument(f"--user-data-dir={user_data_dir}")

    # UA must match the browser that solved the Cloudflare challenge.
    ua_file = os.path.join(os.environ.get("KICK_DATA_DIR", "/config"), "user_agent.txt")
    try:
        if os.path.exists(ua_file):
            with open(ua_file, "r", encoding="utf-8") as fh:
                ua = fh.read().strip()
            if ua:
                opts.add_argument(f"--user-agent={ua}")
    except Exception:
        pass

    if extension_path:
        try:
            if extension_path.lower().endswith(".crx"):
                opts.add_extension(extension_path)
            else:
                opts.add_argument(f"--load-extension={extension_path}")
        except Exception:
            pass

    chrome_executable = os.environ.get("CHROME_BIN")
    if chrome_executable and os.path.exists(chrome_executable):
        opts.binary_location = chrome_executable

    driver_executable = driver_path or os.environ.get("CHROMEDRIVER_PATH") or "chromedriver"
    service = Service(executable_path=driver_executable)
    driver = webdriver.Chrome(service=service, options=opts)

    return driver
