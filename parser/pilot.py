"""Read-only pilot. Only fixed labels, counts and status codes leave the process."""
import os
import socket
import time
from collections import Counter, deque
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from .catalog import BASE, DOC, HOST, ROOTS, Index, address, inspect_html, norm

CONTROL = address(BASE, DOC + "tekhnologi/ochnaya-2-semestr/1 ИСОСП _б_.html")
HISTORICAL = address(BASE, DOC + "aspirantura/31 ИОВ _а_.html")
MAX_PAGES = 35
SAMPLE = 5


def discover(fetch):
    """Breadth first across all roots, with a shared page budget."""
    pending = deque((key, url, 0) for key, url in ROOTS.items())
    seen = set()
    links = {key: {} for key in ROOTS}
    issues = {key: set() for key in ROOTS}
    for_root = Counter()
    while pending:
        key, url, depth = pending.popleft()
        if url in seen:
            continue
        if len(seen) >= MAX_PAGES:
            issues[key].add("LIMIT")
            continue
        seen.add(url)
        for_root[key] += 1
        status, html, final = fetch(url)
        if status != "OK":
            issues[key].add(status)
            continue
        index = Index(final)
        try:
            index.feed(html)
            index.close()
        except (ValueError, AssertionError):
            issues[key].add("BAD_INDEX")
            continue
        for href, label, _ in index.links:
            path = urlsplit(href).path
            if path.startswith(DOC):
                links[key].setdefault(href, label)
            elif (href not in seen and path.startswith(urlsplit(ROOTS[key]).path)
                  and path != urlsplit(url).path):
                if depth < 3:
                    pending.append((key, href, depth + 1))
                else:
                    issues[key].add("DEPTH")
    return links, issues, for_root


def choose(links):
    selected = {CONTROL: "1 ИСОСП (б)"}
    for key in ROOTS:
        for url, label in links[key].items():
            if (url not in selected and url != HISTORICAL and label.strip()
                    and urlsplit(url).path.lower().endswith((".htm", ".html"))):
                selected[url] = label
                break
        if len(selected) == SAMPLE:
            break
    return selected


def audit(fetch, emit):
    links, issues, pages = discover(fetch)
    unique = set()
    for key, refs in links.items():
        unique.update(refs)
        if not refs:
            issues[key].add("NO_LINKS")
        status = ", ".join(sorted(issues[key])) or "OK"
        emit(f"- {key} | страниц {pages[key]} | ссылок {len(refs)} | {status}")
    emit(f"Уникальных ссылок на документы — {len(unique)}")
    selected = choose(links)
    passed = 0
    for i, (url, label) in enumerate(selected.items(), 1):
        status, html, final = fetch(url)
        count = 0
        if status == "OK":
            status, group, events = inspect_html(html)
            if status == "OK" and norm(group) != norm(label):
                status = "GROUP_MISMATCH"
            if status == "OK":
                count = len(events)
                passed += 1
        tag = "Контроль" if url == CONTROL else f"Пример {i}"
        emit(f"- {tag} | {status} | занятий {count} | переход {int(final != url)}")
    status, html, _ = fetch(HISTORICAL)
    if status == "OK":
        status = inspect_html(html)[0]
    emit(f"- Старый адрес (диагностика) | {status}")
    emit(f"Проверено расписаний с совпадением группы — {passed} из {len(selected)}")
    return passed == SAMPLE and not any(issues.values())


def browser_fetch(ctx):
    from playwright.sync_api import Error, TimeoutError as BrowserTimeout

    def fetch(url):
        time.sleep(0.7)
        page = ctx.new_page()
        doc = urlsplit(url).path.startswith(DOC)
        selector = "table" if doc else 'a[href*="raspisanie/"]'
        try:
            response = page.goto(url, timeout=25000, wait_until="domcontentloaded")
            if response is None:
                return "NO_RESPONSE", "", url
            if response.status >= 400:
                return f"HTTP_{response.status}", "", url
            try:
                page.wait_for_selector(selector, timeout=14000, state="attached")
            except BrowserTimeout:
                pass
            page.wait_for_load_state("domcontentloaded", timeout=8000)
            final = address(BASE, page.url)
            if not final or doc != urlsplit(final).path.startswith(DOC):
                return "REDIRECT_REVIEW", "", url
            if page.evaluate("document.documentElement.outerHTML.length") > 5000000:
                return "SIZE_LIMIT", "", final
            return "OK", page.content(), final
        except BrowserTimeout:
            return "TIMEOUT", "", url
        except Error as exc:
            code = "TLS_ERROR" if "ERR_CERT_" in str(exc) else "LOAD_ERROR"
            return code, "", url
        finally:
            page.close()
    return fetch


def guard(route):
    req = route.request
    if req.method == "GET" and req.resource_type == "document" and address(BASE, req.url):
        route.continue_()
    else:
        route.abort()


def run(emit):
    ips = {row[4][0] for row in socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM)}
    if not ips or not all(ip_address(ip).is_global for ip in ips):
        emit("DNS_REJECTED")
        return None
    from playwright.sync_api import sync_playwright
    ip = min(ips, key=lambda x: (":" in x, x))
    target = f"[{ip}]" if ":" in ip else ip
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "HOME", "PATH", "USER", "LANG", "TMPDIR", "TEMP", "TMP", "SYSTEMROOT",
        "USERPROFILE", "APPDATA", "LOCALAPPDATA", "LD_LIBRARY_PATH"}}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(env=env, args=[
            f"--host-resolver-rules=MAP {HOST} {target}, MAP * ~NOTFOUND",
            "--no-proxy-server", "--disable-background-networking"])
        try:
            ctx = browser.new_context(service_workers="block", accept_downloads=False)
            ctx.route("**/*", guard)
            ctx.route_web_socket("**/*", lambda ws: ws.close())
            return audit(browser_fetch(ctx), emit)
        finally:
            browser.close()


def main():
    def emit(line):
        print(line, flush=True)
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf8") as file:
                file.write(line + "\n\n")
    emit("## Проверка каталога расписаний")
    try:
        result = run(emit)
        if result is None:
            return 1
        return 0 if result else 2
    except Exception as exc:
        emit("Ошибка запуска или браузера — " + type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
