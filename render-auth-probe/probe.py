"""Render-only, read-only authentication/lookup probe. No stored browser state."""
import asyncio
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

# Keep browser binaries inside the deployed package, outside Render build-only caches.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")

from playwright.async_api import async_playwright

ORIGINS = {'kfront': 'https://sec.kfront.jp', 'collect': 'https://web4.r-lease.co.jp'}
START = {'kfront': ORIGINS['kfront'] + '/rlroot/CM_0100_Main',
         'collect': ORIGINS['collect'] + '/kaisyu/liquid/index.html'}
REQUIRED = {'kfront': ('KFRONT_LOGIN_ID', 'KFRONT_PASSWORD'),
            'collect': ('COLLECT_COMPANY_CODE', 'COLLECT_USER_ID', 'COLLECT_PASSWORD', 'COLLECT_PROBE_CODE')}

class ProbeStop(Exception):
    def __init__(self, code):
        self.code = code


def missing_keys(target, environ):
    return [key for key in REQUIRED[target] if not environ.get(key)]


def safe_result(target, stage, code, **counts):
    allowed = {'recordCount', 'pageCount', 'completedRecordCount', 'matchedCount', 'missingKeys'}
    return {'target': target, 'stage': stage, 'code': code,
            **{k: v for k, v in counts.items() if k in allowed}}


def request_allowed(url, method, phase, origin, navigation=False):
    parsed = urlsplit(url)
    if parsed.scheme in ('data', 'blob', 'about'):
        return True
    if parsed.scheme != 'https' or parsed.netloc != urlsplit(origin).netloc:
        return False
    if method in ('GET', 'HEAD'):
        return True
    # Only login and search clicks are implemented. No registration/update code exists.
    return method == 'POST' and phase in ('login', 'search')


async def detect_block(page):
    # Classify from rendered site messages; never export raw text.
    text = (await page.locator('body').inner_text()).lower()
    if re.search(r'captcha|verify you are human|access denied|automated (access|traffic)|ロボットでは|アクセスが拒否', text):
        raise ProbeStop('verification_or_access_denied')
    if 'システムエラーが発生' in text:
        raise ProbeStop('site_system_error')


async def kfront(page, phase, watch_code=None):
    phase['value'] = 'login'
    await page.goto(START['kfront'], wait_until='domcontentloaded')
    await detect_block(page)
    if await page.locator('input[name="password"]').is_visible():
        await page.locator('input[name="loginId"]').fill(os.environ['KFRONT_LOGIN_ID'])
        await page.locator('input[name="password"]').fill(os.environ['KFRONT_PASSWORD'])
        await page.get_by_role('button', name='ログイン', exact=True).click()
    # Positive authenticated signal, not just a changed URL.
    try:
        await page.locator('a[href="/rlroot/CM_0012_Logout"]').wait_for(timeout=15000)
    except Exception:
        await detect_block(page)
        raise ProbeStop('login_not_confirmed') from None
    phase['value'] = 'read'
    await page.locator('a[href="#tccSideMenu"]').click()
    await page.get_by_role('link', name='申込結果照会', exact=True).click()
    phase['value'] = 'search'
    await page.get_by_role('button', name='検索', exact=True).click()
    await page.get_by_role('button', name='csv出力', exact=True).wait_for(timeout=15000)
    await detect_block(page)
    # Only counts leave the page. No bank/name/code values are returned.
    count = completed = 0
    watched = []
    seen = set()
    for number in range(1, 11):
        rows = await page.get_by_role('row').evaluate_all('''rs => rs.filter(r => r.querySelectorAll('td').length === 15).map(r => {const cs=[...r.querySelectorAll('td')];return [cs[1].innerText,cs[2].innerText,cs[6].innerText]})''')
        signature = tuple(tuple(row) for row in rows)
        if signature in seen:
            raise ProbeStop('pagination_not_confirmed')
        seen.add(signature)
        count += len(rows)
        completed += sum(row[1] in ('正常完了', '完了') for row in rows)
        if watch_code is not None:
            known = {'正常完了', '完了', '登録処理中', '受付処理中', '処理中', 'エラー', '中止', ''}
            watched.extend(row[1] if row[1] in known else 'unrecognized_status'
                           for row in rows if row[2].strip() == watch_code)
        next_page = page.get_by_role('button', name=str(number + 1), exact=True)
        if await next_page.count() == 0 or not await next_page.is_enabled():
            result = {'recordCount': count, 'pageCount': number, 'completedRecordCount': completed}
            if watch_code is not None:
                result.update(watchedCode=watch_code, watchedStatuses=watched)
            return result
        if number == 10:
            raise ProbeStop('page_limit_reached')
        await next_page.click()
        await detect_block(page)
    raise ProbeStop('pagination_not_confirmed')


async def collect(page, phase):
    phase['value'] = 'login'
    await page.goto(START['collect'], wait_until='domcontentloaded')
    await detect_block(page)
    await page.locator('input[name="kaishaCd"]').fill(os.environ['COLLECT_COMPANY_CODE'])
    await page.locator('input[name="userId"]').fill(os.environ['COLLECT_USER_ID'])
    await page.locator('input[name="password"]').fill(os.environ['COLLECT_PASSWORD'])
    await page.locator('input[name="forward_login"]').click()
    menu = page.get_by_role('button', name='■請求先顧客情報管理', exact=True)
    try:
        await menu.wait_for(timeout=15000)
    except Exception:
        await detect_block(page)
        raise ProbeStop('login_not_confirmed') from None
    # Only follow the existing customer search UI, never registration/details/edit.
    phase['value'] = 'read'
    await menu.click()
    code = os.environ['COLLECT_PROBE_CODE']
    if not re.fullmatch(r'\d{1,15}', code):
        raise ProbeStop('probe_code_invalid')
    await page.locator('#searchKokyakuNo').fill(code)
    await page.locator('#matchTypeKokyakuNo').select_option('2')
    await page.get_by_role('checkbox').check()
    phase['value'] = 'search'
    await page.get_by_role('button', name='検索', exact=True).click()
    await detect_block(page)
    try:
        await page.get_by_role('button', name='ダウンロード', exact=True).wait_for(timeout=10000)
    except Exception:
        # No result is still a successful authenticated search when explicitly reported.
        if '入力した検索条件にあうデータがありません' in await page.locator('body').inner_text():
            return {'matchedCount': 0}
        raise ProbeStop('search_not_confirmed') from None
    matches = await page.get_by_role('row').evaluate_all('''rs => rs.filter(r=>r.querySelectorAll(':scope > td').length===12).length''')
    return {'matchedCount': matches}


async def probe_target(target):
    if target not in ORIGINS:
        return safe_result('unknown', 'configuration', 'target_invalid')
    missing = missing_keys(target, os.environ)
    if missing:
        return safe_result(target, 'configuration', 'credentials_missing', missingKeys=missing)
    phase = {'value': 'browser_start'}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context = await browser.new_context(accept_downloads=False, ignore_https_errors=False)
                async def guard(route):
                    req = route.request
                    if request_allowed(req.url, req.method, phase['value'], ORIGINS[target], req.is_navigation_request()):
                        await route.continue_()
                    else:
                        await route.abort()
                await context.route('**/*', guard)
                page = await context.new_page()
                page.set_default_timeout(15000)
                values = await (kfront(page, phase) if target == 'kfront' else collect(page, phase))
                return safe_result(target, 'complete', 'login_and_lookup_confirmed', **values)
            finally:
                await browser.close()
    except ProbeStop as error:
        return safe_result(target, phase['value'], error.code)
    except Exception:
        # Raw Playwright exceptions may include values passed to fill(). Never return/log them.
        return safe_result(target, phase['value'], 'browser_or_site_error')


async def preflight():
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            await browser.close()
        return {'code': 'browser_ready'}
    except Exception as error:
        # Return fixed diagnostics only; never return a raw browser exception.
        message = str(error).lower()
        if "executable doesn't exist" in message:
            code = 'browser_binary_missing'
        elif 'shared libraries' in message or 'missing dependencies' in message:
            code = 'browser_os_dependencies_missing'
        else:
            code = 'browser_unavailable'
        return {'code': code}


async def run_probe(target='all'):
    targets = ('kfront', 'collect') if target == 'all' else (target,)
    return {'checkedAt': datetime.now(timezone.utc).isoformat(),
            'mode': 'read_only', 'results': [await probe_target(t) for t in targets]}


if __name__ == '__main__':
    import json
    print(json.dumps(asyncio.run(run_probe()), ensure_ascii=False))
