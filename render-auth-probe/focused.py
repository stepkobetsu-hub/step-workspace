"""Explicit one-shot read-only check. Never imported by the normal task entrypoint."""
import argparse
import asyncio
import json
import os
import re
from datetime import datetime, timezone
from probe import (async_playwright, ORIGINS, ProbeStop, collect, detect_block,
                   kfront, missing_keys, request_allowed)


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
                values = await collect(page, phase)
                phase['value'] = 'search'  # Allow the empty form's navigation POST only.
                await page.get_by_role('button', name='個別登録', exact=True).click()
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
                        'fieldPresence': present, 'submitClicked': False,
                        'matchedCount': values.get('matchedCount')}
            finally:
                await browser.close()
    except ProbeStop as error:
        return {'target': target, 'stage': phase['value'], 'code': error.code}
    except Exception:
        return {'target': target, 'stage': phase['value'], 'code': 'browser_or_site_error'}


async def run(student_code):
    if not re.fullmatch(r'\d{1,15}', student_code):
        return {'code': 'student_code_invalid'}
    return {'checkedAt': datetime.now(timezone.utc).isoformat(), 'mode': 'read_only',
            'results': [await check_one(target, student_code) for target in ('kfront', 'collect')]}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--student-code', required=True)
    args = parser.parse_args()
    print('STEP_FOCUSED_CHECK=' + json.dumps(asyncio.run(run(args.student_code)), ensure_ascii=False), flush=True)
