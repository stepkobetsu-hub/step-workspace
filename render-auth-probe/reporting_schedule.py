"""Read only the Collect report calendar. No customer or registration actions."""
import os
import re
import unicodedata
from datetime import date, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from probe import ORIGINS, START, ProbeStop, async_playwright, detect_block

TOKYO = ZoneInfo("Asia/Tokyo")
SCHEDULE_NAMES = {"スケジュール", "回収スケジュール", "口座振替スケジュール", "振替スケジュール", "スケジュール照会"}
REPORT_HEADERS = {"振替結果報告日", "引落結果報告日", "引き落とし結果報告日", "回収結果報告日", "振替結果データ報告日"}
DEBIT_HEADERS = {"振替日", "引落日", "引き落とし日"}


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lstrip("■●")


def date_in_cell(text):
    match = re.fullmatch(r"(20\d{2})[年/.-](\d{1,2})[月/.-](\d{1,2})日?(?:\([月火水木金土日](?:曜(?:日)?)?\))?", normalized(text))
    if match is None:
        return None
    try:
        return date(*map(int, match.groups()))
    except ValueError:
        return None


def report_day(rows, target):
    candidates = set()
    indices = None
    for row in rows:
        headers = [normalized(cell) for cell in row]
        debit_columns = [i for i, label in enumerate(headers) if label in DEBIT_HEADERS]
        report_columns = [i for i, label in enumerate(headers) if label in REPORT_HEADERS]
        if len(debit_columns) == len(report_columns) == 1:
            indices = debit_columns[0], report_columns[0]
            continue
        if indices is None or len(row) <= max(indices):
            continue
        debit, report = [date_in_cell(row[i]) for i in indices]
        if debit and report and 0 <= (report - debit).days <= 45:
            candidates.add((debit, report))
    matching = sorted((debit, report) for debit, report in candidates if report == target)
    if len(matching) == 1:
        return {"code": "report_date_confirmed", "reportDate": target.isoformat(), "debitDate": matching[0][0].isoformat()}
    if len(matching) > 1:
        return {"code": "schedule_ambiguous"}
    # Only declare that today is excluded when this table covers both sides of today.
    if candidates and min(r for _, r in candidates) < target < max(r for _, r in candidates):
        return {"code": "not_report_date", "nextReportDate": min(r for _, r in candidates if r > target).isoformat()}
    return {"code": "schedule_unverified"}


async def reporting_schedule():
    now = datetime.now(TOKYO)
    if not 8 <= now.hour < 22:
        return {"code": "collect_unavailable"}
    keys = ("COLLECT_COMPANY_CODE", "COLLECT_USER_ID", "COLLECT_PASSWORD")
    if any(not os.environ.get(k) for k in keys):
        return {"code": "credentials_missing"}
    step = "login"
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(accept_downloads=False, ignore_https_errors=False)
            try:
                async def guard(route):
                    request = route.request
                    url = urlsplit(request.url)
                    allowed = url.scheme == "https" and url.netloc == urlsplit(ORIGINS["collect"]).netloc
                    allowed = allowed and (request.method in ("GET", "HEAD") or
                        (request.method == "POST" and step in ("login", "schedule") and request.is_navigation_request()))
                    if allowed:
                        await route.continue_()
                    else:
                        await route.abort()

                await context.route("**/*", guard)
                page = await context.new_page()
                page.set_default_timeout(15000)
                await page.goto(START["collect"], wait_until="domcontentloaded")
                await detect_block(page)
                for field, secret in zip(("kaishaCd", "userId", "password"), keys):
                    await page.locator(f'input[name="{field}"]').fill(os.environ[secret])
                await page.locator('input[name="forward_login"]').click()
                try:
                    await page.get_by_role("button", name="■請求先顧客情報管理", exact=True).wait_for()
                except Exception:
                    await detect_block(page)
                    body = await page.locator("body").inner_text()
                    if re.search(r"二段階認証|多要素認証|ワンタイムパスワード|認証コードを入力", body):
                        return {"code": "additional_verification_required"}
                    if re.search(r"ご利用時間外|利用時間外|メンテナンス中", body):
                        return {"code": "collect_unavailable"}
                    if re.search(r"パスワード.{0,12}(違|間違|誤|正しく)|ログイン認証に失敗", body):
                        return {"code": "authentication_rejected"}
                    return {"code": "login_not_confirmed"}

                step = "read"
                controls = page.locator('a:visible, button:visible, input[type="button"]:visible, input[type="submit"]:visible')
                labels = await controls.evaluate_all("(items) => items.map(e => (e.innerText || e.value || e.getAttribute('alt') || '').trim())")
                hits = [i for i, label in enumerate(labels) if normalized(label) in SCHEDULE_NAMES]
                if len(hits) != 1:
                    words = sorted({normalized(label) for label in labels if re.fullmatch(
                        r"[ァ-ヶー一-龯ぁ-ん]{1,22}", normalized(label)) and re.search("スケジュール|結果|照会", normalized(label))})
                    return {"code": "schedule_menu_unverified", "menuLabels": words[:20]}

                step = "schedule"
                await controls.nth(hits[0]).click()
                await page.wait_for_load_state("domcontentloaded")
                step = "read"
                await detect_block(page)
                if re.search(r"権限がありません|利用する権限", await page.locator("body").inner_text()):
                    return {"code": "schedule_permission_denied"}
                rows = await page.locator("table tr").evaluate_all("(rows) => rows.map(r => [...r.querySelectorAll(':scope > th,:scope > td')].map(c => c.innerText))")
                return report_day(rows, now.date())
            finally:
                await browser.close()
    except ProbeStop as error:
        return {"code": error.code, "step": step}
    except Exception:
        return {"code": "browser_or_site_error", "step": step}
