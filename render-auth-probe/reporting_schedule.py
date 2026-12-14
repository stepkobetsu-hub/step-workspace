"""Read the STEP Collect calendar and retrieve matching results on the report day."""
import csv
import hashlib
import io
import os
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from probe import ORIGINS, START, ProbeStop, async_playwright, detect_block

TOKYO = ZoneInfo("Asia/Tokyo")
SCHEDULE_URL = ORIGINS["collect"] + "/kaisyu/common/submenu-control?submenuForward=D41_W10"
DEPARTMENT = "個別指導ステップ"
RESULT_MAX_BYTES = 2_000_000


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def month_range(text):
    m = re.fullmatch(r"(20\d{2})年(\d{1,2})月度[~～](20\d{2})年(\d{1,2})月度スケジュール", normalized(text))
    if not m:
        return None
    y1, m1, y2, m2 = map(int, m.groups())
    try:
        first, last = date(y1, m1, 1), date(y2, m2, 1)
    except ValueError:
        return None
    if not 0 < (y2 - y1) * 12 + m2 - m1 <= 11:
        return None
    return first, last


def date_in_cell(text, year, month):
    m = re.fullmatch(r"(\d{1,2})月(\d{1,2})日\(([月火水木金土日])\)", normalized(text))
    if not m:
        return None
    mth, day, weekday = m.groups()
    try:
        result = date(year + (int(mth) < month), int(mth), int(day))
    except ValueError:
        return None
    return result if "月火水木金土日"[result.weekday()] == weekday else None


def report_day(rows, target):
    periods = {period for row in rows for cell in row if (period := month_range(cell))}
    if len(periods) != 1 or not any(normalized(cell) == "27日(引落日)" for row in rows for cell in row):
        return {"code": "schedule_unverified"}
    first, last = next(iter(periods))
    debit = None
    period = None
    candidates = set()
    for row in rows:
        cells = [normalized(cell) for cell in row]
        if not cells:
            continue
        m = re.fullmatch(r"(\d{1,2})月度", cells[0])
        if m:
            month = int(m[1])
            try:
                period = date(first.year + (month < first.month), month, 1)
            except ValueError:
                return {"code": "schedule_unverified"}
            debit = None
            continue
        if period is None or not first <= period <= last or len(cells) != 2:
            continue
        if cells[0] == "口座振替日":
            debit = date_in_cell(cells[1], period.year, period.month)
        if cells[0] == "回収結果連絡日" and debit is not None:
            report = date_in_cell(cells[1], period.year, period.month)
            following = date(period.year + (period.month == 12), period.month % 12 + 1, 1)
            if report and period <= debit and (debit - following).days < 7 and 0 <= (report - debit).days <= 45:
                candidates.add((period, debit, report))
    matching = [item for item in candidates if item[2] == target]
    if len(matching) > 1:
        return {"code": "schedule_ambiguous"}
    if matching:
        period, debit, report = matching[0]
        return {"code": "report_date_confirmed", "reportDate": report.isoformat(),
                "debitDate": debit.isoformat(), "collectionMonth": period.strftime("%Y-%m")}
    # Require complete coverage through a later scheduled date before saying today is excluded.
    months = (last.year - first.year) * 12 + last.month - first.month + 1
    if len(candidates) == months and min(r for _, _, r in candidates) <= target < max(r for _, _, r in candidates):
        period, debit, report = min((item for item in candidates if item[2] > target), key=lambda item: item[2])
        return {"code": "not_report_date", "nextReportDate": report.isoformat(),
                "debitDate": debit.isoformat(), "collectionMonth": period.strftime("%Y-%m")}
    return {"code": "schedule_unverified"}


def parse_results(raw, debit_date, expected_count):
    if not 0 < len(raw) <= RESULT_MAX_BYTES:
        raise ProbeStop("result_size_invalid")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = raw.decode("cp932")
        except UnicodeDecodeError:
            raise ProbeStop("result_encoding_invalid") from None
    try:
        rows = list(csv.reader(io.StringIO(content, newline=""), strict=True))
    except csv.Error:
        raise ProbeStop("result_layout_unverified") from None
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows or len(rows[0]) != 9 or rows[0][0].strip() != "顧客番号" or rows[0][8].strip() != "振替結果コード":
        raise ProbeStop("result_layout_unverified")
    if len(rows) != expected_count + 1 or expected_count < 1:
        raise ProbeStop("result_count_mismatch")
    expected_day = debit_date.replace("-", "")
    seen, records, failures = set(), [], []
    for row in rows[1:]:
        if len(row) != 9:
            raise ProbeStop("result_layout_unverified")
        student, day, amount, code = [row[i].strip() for i in (0, 2, 7, 8)]
        if day != expected_day:
            raise ProbeStop("result_date_mismatch")
        if not re.fullmatch(r"[0-9]{3,8}", student) or student in seen or not re.fullmatch(r"[0-9]{1,9}", amount) or not re.fullmatch(r"[0-9]{1,3}", code):
            raise ProbeStop("result_layout_unverified")
        seen.add(student)
        amount_value = int(amount)
        if not 0 < amount_value <= 100_000_000:
            raise ProbeStop("result_layout_unverified")
        record = {"id": student, "amount": amount_value, "code": str(int(code))}
        records.append(record)
        if record["code"] != "0":
            failures.append(record)
    return {"totalRows": expected_count, "records": records, "failures": failures,
            "resultDigest": hashlib.sha256(raw).hexdigest()}


async def download_results(page, calendar):
    await page.get_by_role("button", name="メニュー画面へ", exact=True).click()
    await page.get_by_role("button", name="■回収情報照会", exact=True).click()
    await page.get_by_role("button", name="口座振替回収済明細ダウンロード", exact=True).click()
    await page.get_by_role("heading", name="◆回収明細一覧", exact=True).wait_for()
    await detect_block(page)
    if "/kaisyu/A5/" not in urlsplit(page.url).path:
        raise ProbeStop("result_screen_unverified")
    date_label = calendar["debitDate"].replace("-", "/")
    row = page.get_by_role("cell", name=date_label, exact=True).locator("..").filter(
        has=page.get_by_role("cell", name=DEPARTMENT, exact=True))
    matches = await row.count()
    if not matches:
        return {**calendar, "code": "result_not_published"}
    if matches != 1:
        raise ProbeStop("result_row_ambiguous")
    cells = row.locator(":scope > td")
    if await cells.count() != 8:
        raise ProbeStop("result_layout_unverified")
    count = normalized(await cells.nth(3).inner_text()).replace(",", "")
    if not re.fullmatch(r"[0-9]{1,5}", count):
        raise ProbeStop("result_count_mismatch")
    expected_amount = normalized(await cells.nth(4).inner_text()).replace(",", "").removesuffix("円")
    if not re.fullmatch(r"[0-9]{1,14}", expected_amount):
        raise ProbeStop("result_amount_mismatch")
    button = row.get_by_role("button", name=re.compile(r"^(再)?ダウンロード$"))
    if await button.count() != 1 or not await button.is_enabled():
        return {**calendar, "code": "result_not_published"}
    async with page.expect_download(timeout=20000) as event:
        await button.click()
    download = await event.value
    try:
        if not re.fullmatch(r"[^/\\]+\.txt", download.suggested_filename, re.IGNORECASE):
            raise ProbeStop("result_file_type_unverified")
        path = Path(await download.path())
        if path.stat().st_size > RESULT_MAX_BYTES:
            raise ProbeStop("result_size_invalid")
        report = parse_results(path.read_bytes(), calendar["debitDate"], int(count))
        if sum(record["amount"] for record in report["records"]) != int(expected_amount):
            raise ProbeStop("result_amount_mismatch")
        return {**calendar, **report, "code": "result_ready"}
    finally:
        await download.delete()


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
            context = await browser.new_context(accept_downloads=True, ignore_https_errors=False)
            try:
                async def guard(route):
                    request = route.request
                    url = urlsplit(request.url)
                    allowed = url.scheme == "https" and url.netloc == urlsplit(ORIGINS["collect"]).netloc
                    allowed = allowed and (request.method in ("GET", "HEAD") or (
                        request.method == "POST" and request.is_navigation_request()
                        and step in ("login", "schedule", "result") and url.path.startswith("/kaisyu/")))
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
                    await page.get_by_role("button", name="■回収情報照会", exact=True).wait_for()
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

                step = "schedule"
                await page.goto(SCHEDULE_URL, wait_until="domcontentloaded")
                await detect_block(page)
                await page.get_by_role("button", name="口座振替スケジュール参照", exact=True).click()
                await page.get_by_role("heading", name="◆スケジュール照会（口座振替）", exact=True).wait_for()
                await detect_block(page)
                if not urlsplit(page.url).path.endswith("/D41_W10DSP"):
                    raise ProbeStop("schedule_unverified")

                rows = await page.locator("tr").evaluate_all("""(rows) => rows
                    .filter(r => !r.querySelector('table'))
                    .map(r => [...r.cells].map(c => c.innerText.trim()))""")
                calendar = report_day(rows, now.date())
                if calendar["code"] != "report_date_confirmed":
                    return calendar
                step = "result"
                return await download_results(page, calendar)
            finally:
                await context.close()
                await browser.close()
    except ProbeStop as error:
        return {"code": error.code, "step": step}
    except Exception:
        return {"code": "browser_or_site_error", "step": step}
