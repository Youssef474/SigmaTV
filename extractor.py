from playwright.sync_api import sync_playwright
import time
import re
from urllib.parse import urlparse

BLOCKED_DOMAINS_OR_TOKENS = [
    "google-analytics", "googletagmanager", "doubleclick", "googlesyndication",
    "adtrafficquality", "pagead", "adsbygoogle", "adservice", "adserver",
    "popads", "exoclick", "histats", "cloudflareinsights", "fonts.googleapis",
    "luugy.com", "rtmark.net", "smockeddesmoid", "isoflorcowponydrawees",
    "kylepremixpliny", "rassledtutrice", "llvpn.com", "recaptcha", "bootstrapcdn"
]

BLOCKED_ASSET_EXTS = (
    ".css", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".woff", ".woff2", ".ttf", ".ico"
)


def _is_blocked(target_url: str) -> bool:
    lower = (target_url or "").lower()
    if any(token in lower for token in BLOCKED_DOMAINS_OR_TOKENS):
        return True
    path_only = urlparse(lower).path
    if path_only.endswith(BLOCKED_ASSET_EXTS):
        return True
    return False


def _looks_like_direct_download(target_url: str, page_url: str) -> bool:
    if not target_url or target_url == page_url or _is_blocked(target_url):
        return False
    lower = target_url.lower()
    path_only = urlparse(lower).path
    if any(path_only.endswith(ext) for ext in [".mp4", ".mkv", ".avi", ".mov", ".zip", ".rar", ".7z"]):
        return True
    if "gamescdn" in lower or any(tok in lower for tok in ["/d/", "/dl/", "get_file", "file="]):
        if not path_only.endswith((".js", ".mjs", ".json", ".xml", ".html", ".htm", ".php")):
            return True
    return False


def get_direct_download_link(url: str) -> str:
    print(f"🔍 Extractor trying to resolve URL: {url}")
    if not any(domain in url.lower() for domain in ["updown.cam", "1cloudfile.com"]):
        return url

    captured_links = []
    after_click = [False]

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled"
            ]
        )
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            accept_downloads=True
        )

        # إخفاء علامة webdriver البسيطة
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")

        def route_handler(route):
            req_url = route.request.url
            if _is_blocked(req_url):
                route.abort()
            else:
                route.continue_()

        context.route("**/*", route_handler)
        page = context.new_page()

        def add_link(candidate: str, priority: bool = False):
            if not candidate or _is_blocked(candidate):
                return
            if candidate not in captured_links:
                if priority:
                    captured_links.append(candidate)
                else:
                    captured_links.append(candidate)

        def attach_listeners(target_page, label="MAIN"):
            def handle_request(request):
                req_url = request.url
                if _is_blocked(req_url):
                    return
                if after_click[0]:
                    print(f"📡 [AFTER CLICK | {label} | REQ] {request.method} -> {req_url}")
                if _looks_like_direct_download(req_url, url):
                    is_media = any(
                        urlparse(req_url.lower()).path.endswith(ext)
                        for ext in [".mp4", ".mkv", ".avi", ".mov", ".zip", ".rar", ".7z"]
                    )
                    add_link(req_url, priority=is_media)

            def handle_response(response):
                try:
                    resp_url = response.url
                    if _is_blocked(resp_url):
                        return

                    headers = {k.lower(): v.lower() for k, v in response.headers.items()}
                    content_type = headers.get("content-type", "")
                    content_disp = headers.get("content-disposition", "")
                    content_len = headers.get("content-length", "-")
                    loc_header = response.headers.get("location") or response.headers.get("Location")

                    if after_click[0]:
                        print(
                            f"📥 [AFTER CLICK | {label} | RES {response.status}] "
                            f"len={content_len} | type={content_type[:40]} | disp={content_disp[:30]} | "
                            f"loc={loc_header or '-'} -> {resp_url}"
                        )

                    if loc_header and _looks_like_direct_download(loc_header, url):
                        add_link(loc_header, priority=True)

                    try:
                        size_val = int(content_len)
                    except ValueError:
                        size_val = 0

                    is_real_file = (
                        "attachment" in content_disp
                        or "video/" in content_type
                        or "application/octet-stream" in content_type
                        or "application/zip" in content_type
                        or "application/x-rar" in content_type
                        or size_val > 1024 * 1024
                    )

                    if is_real_file:
                        add_link(resp_url, priority=True)
                    elif _looks_like_direct_download(resp_url, url):
                        add_link(resp_url, priority=False)
                except Exception:
                    pass

            def handle_download(download):
                try:
                    dl_url = download.url
                    if not _is_blocked(dl_url):
                        if after_click[0]:
                            print(f"⬇️ [AFTER CLICK | {label} | DOWNLOAD EVENT] {dl_url}")
                        add_link(dl_url, priority=True)
                except Exception:
                    pass

            target_page.on("request", handle_request)
            target_page.on("response", handle_response)
            target_page.on("download", handle_download)

        attach_listeners(page, "MAIN")
        context.on("page", lambda new_page: (
            print(f"🪟 [AFTER CLICK | NEW POPUP PAGE] {new_page.url}"),
            attach_listeners(new_page, "POPUP")
        ))

        try:
            page.goto(url, timeout=60000, wait_until="domcontentloaded")
            print("⏳ Page loaded, looking for download button...")

            selectors = [
                "text=Create download link",
                "text=Download",
                "text=Free Download",
                "text=Click Here",
                "button#downloadbtn",
                "a.download-btn",
                "a.btn-primary",
                "input[type='submit']",
                "a:has-text('Download')"
            ]

            for selector in selectors:
                try:
                    loc = page.locator(selector).first
                    if loc.is_visible(timeout=3000):
                        after_click[0] = True
                        print(f"🖱️ Clicking button using: {selector}")
                        loc.click()
                        print(f"✅ Clicked button using: {selector}")
                        break
                except Exception:
                    continue

            if not after_click[0]:
                after_click[0] = True
                print("ℹ️ No button clicked; monitoring page activity anyway...")

            # انتظار حتى 18 ثانية بعد الكليك ومحاولة ضغط أي زر يظهر بعد العداد
            for i in range(18):
                has_explicit_media = any(
                    any(urlparse(l.lower()).path.endswith(ext) for ext in [".mp4", ".mkv", ".avi", ".mov", ".zip", ".rar", ".7z"])
                    for l in captured_links
                )
                if has_explicit_media:
                    break
                if i in (5, 10, 15):
                    for selector in selectors:
                        try:
                            loc = page.locator(selector).first
                            if loc.is_visible(timeout=1000):
                                loc.click()
                                print(f"🔁 Clicked step at {i}s using: {selector}")
                                break
                        except Exception:
                            continue
                time.sleep(1)

            # فحص الروابط والـ HTML لأي رابط gamescdn أو ملف مباشر
            for idx, pg in enumerate(context.pages):
                try:
                    print(f"🌐 [AFTER CLICK | PAGE #{idx} URL] {pg.url}")
                    if _looks_like_direct_download(pg.url, url):
                        add_link(pg.url, priority=True)

                    for a in pg.locator("a").all():
                        href = a.get_attribute("href")
                        if not href:
                            continue
                        if href.startswith("/"):
                            parsed = urlparse(url)
                            href = f"{parsed.scheme}://{parsed.netloc}{href}"
                        if _looks_like_direct_download(href, url):
                            print(f"🔗 [AFTER CLICK | PAGE #{idx} <a href>] {href}")
                            add_link(href, priority=False)

                    html_content = pg.content()
                    for match in re.findall(r'https?://[^\s\'"<>()]+', html_content):
                        clean_match = match.rstrip('\\/"\'')
                        if _looks_like_direct_download(clean_match, url):
                            print(f"🧩 [AFTER CLICK | PAGE #{idx} HTML MATCH] {clean_match}")
                            add_link(clean_match, priority=False)
                except Exception:
                    pass

            if captured_links:
                media_links = [
                    l for l in captured_links
                    if any(urlparse(l.lower()).path.endswith(ext) for ext in [".mp4", ".mkv", ".avi", ".mov", ".zip", ".rar", ".7z"])
                ]
                best_link = media_links[0] if media_links else captured_links[0]
                print(f"🔗 Successfully captured direct link: {best_link}")
                return best_link

            print("⚠️ No direct media/download URL captured; returning current page URL.")
            return page.url

        except Exception as e:
            print(f"❌ Extractor Error on {url}: {e}")
            return url
        finally:
            browser.close()