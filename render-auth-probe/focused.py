"""Explicit one-shot read-only check. Never imported by the normal task entrypoint."""
import argparse
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from probe import (async_playwright, ORIGINS, START, ProbeStop, detect_block,
                   kfront, missing_keys, request_allowed)


async def diagnostics(page, target, student_code, error):
    # Fixed labels/counts only; no raw exception, account inputs, names, or bank fields.
    message = str(error)
    kind = 'timeout' if type(error).__name__ == 'TimeoutError' else 'operation_error'
    if 'strict mode violation' in message:
        kind = 'ambiguous_control'
    if 'unexpected keyword argument' in message:
        kind = 'function_signature'
    data = {'errorKind': kind}
    for label in ('検索', 'csv出力', '個別登録', '登録'):
        data[label + 'Buttons'] = await page.get_by_role('button', name=label, exact=True).count()
    data['formEntryButtons'] = await page.get_by_role('button', name=re.compile('個別登録')).count()
    data['formEntryLinks'] = await page.get_by_role('link', name=re.compile('個別登録')).count()
    text = await page.locator('body').inner_text()
    data['systemErrorVisible'] = bool(re.search(r'システム.{0,8}エラー|エラー.{0,8}発生', text))
    data['loginRequiredVisible'] = 'ログイン' in text and await page.locator('input[name="password"]').count() > 0
    data['visibleControlNames'] = await page.locator('input,button,a').evaluate_all('''es=>es.filter(e=>e.getClientRects().length && (e.tagName!=='INPUT' || ['button','submit','image'].includes(e.type))).map(e=>(e.innerText || e.value || e.alt || '').trim()).filter(s=>s && s.length<40 && /登録|検索|戻|請求先顧客/.test(s)).map(s=>s.replace(/[0-9０-９]+/g,'#')).slice(0,20)''')
    if target == 'kfront':
        rows = await page.get_by_role('row').evaluate_all('''rs=>rs.filter(r=>r.querySelectorAll('td').length===15).map(r=>{let c=[...r.querySelectorAll('td')];return [c[2].innerText,c[6].innerText]})''')
        known = {'正常完了', '完了', '登録処理中', '受付処理中', '処理中', 'エラー', '中止', ''}
        data['watchedStatusesOnCurrentPage'] = [r[0] if r[0] in known else 'unrecognized_status' for r in rows if r[1].strip()==student_code]
        data['currentPageRowCount'] = len(rows)
    return data


async def check_one(target, student_code):
    missing = missing_keys(target, os.environ)
    if missing:
        return {'target': target, 'code': 'credentials_missing', 'missingKeys': missing}
    phase = {'value': 'browser_start'}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context = await browser.new_context(accept_downloads=False, ignore_https_errors=False)
                async def guard(route):
                    req = route.request
                    if request_allowed(req.url, req.method, phase['value'], ORIGINS[target]):
                        await route.continue_()
                    else:
                        await route.abort()
                await context.route('**/*', guard)
                page = await context.new_page()
                page.set_default_timeout(15000)
                if target == 'kfront':
                    values = await kfront(page, phase, watch_code=student_code)
                    return {'target': target, 'code': 'lookup_confirmed', **values}
                phase['value'] = 'login'
                await page.goto(START['collect'], wait_until='domcontentloaded')
                await detect_block(page)
                await page.locator('input[name="kaishaCd"]').fill(os.environ['COLLECT_COMPANY_CODE'])
                await page.locator('input[name="userId"]').fill(os.environ['COLLECT_USER_ID'])
                await page.locator('input[name="password"]').fill(os.environ['COLLECT_PASSWORD'])
                await page.locator('input[name="forward_login"]').click()
                menu = page.get_by_role('button', name='■請求先顧客情報管理', exact=True)
                await menu.wait_for(timeout=15000)
                phase['value'] = 'search'  # Empty navigation only; do not perform customer search.
                await menu.click()
                entry = page.get_by_role('button', name=re.compile('個別登録'))
                try:
                    await entry.wait_for(timeout=10000)
                except Exception:
                    entry = page.get_by_role('link', name=re.compile('個別登録'))
                    await entry.wait_for(timeout=5000)
                await entry.click()
                phase['value'] = 'read'  # Block further POSTs before inspecting the form.
                await detect_block(page)
                await page.get_by_role('button', name='登録', exact=True).wait_for(timeout=10000)
                text = await page.locator('body').inner_text()
                labels = ('請求先顧客番号', '請求先顧客名', '請求先顧客名カナ', '口座名義人')
                present = {label: label in text for label in labels}
                inputs = await page.locator('input:not([type="hidden"]):not([type="submit"]):not([type="button"])').count()
                if not all(present.values()) or inputs < 5:
                    raise ProbeStop('registration_form_not_confirmed')
                screen = re.search(r'\bA\d{4}\b', text)
                return {'target': target, 'code': 'registration_form_confirmed',
                        'screenId': screen.group(0) if screen else None,
                        'fieldPresence': present, 'submitClicked': False}
            except Exception as error:
                code = error.code if isinstance(error, ProbeStop) else 'browser_or_site_error'
                try:
                    diagnostic = await diagnostics(page, target, student_code, error)
                except Exception:
                    diagnostic = {'errorKind': 'diagnostics_unavailable'}
                return {'target': target, 'stage': phase['value'], 'code': code, **diagnostic}
            finally:
                await browser.close()
    except ProbeStop as error:
        return {'target': target, 'stage': phase['value'], 'code': error.code}
    except Exception:
        return {'target': target, 'stage': phase['value'], 'code': 'browser_or_site_error'}


async def run(student_code, target='all'):
    if not re.fullmatch(r'\d{1,15}', student_code):
        return {'code': 'student_code_invalid'}
    if target not in ('all', 'kfront', 'collect'):
        return {'code': 'target_invalid'}
    targets = ('kfront', 'collect') if target == 'all' else (target,)
    return {'checkedAt': datetime.now(timezone.utc).isoformat(), 'mode': 'read_only',
            'results': [await check_one(item, student_code) for item in targets]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--student-code', required=True)
    parser.add_argument('--target', choices=('all','kfront','collect'), default='all')
    args = parser.parse_args()
    print('STEP_FOCUSED_CHECK=' + json.dumps(asyncio.run(run(args.student_code, args.target)), ensure_ascii=False), flush=True)
