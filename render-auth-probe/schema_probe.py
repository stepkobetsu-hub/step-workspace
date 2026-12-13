"""Explicit inspection of CSV headers and blank form controls; no field values."""
import asyncio
import csv
import io
import json
import os
from probe import async_playwright, START, ORIGINS, request_allowed, detect_block


async def run():
    out = {}
    for target in ('kfront', 'collect'):
        phase = {'value': 'login'}
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                try:
                    context = await browser.new_context(accept_downloads=True)
                    async def guard(route):
                        if request_allowed(route.request.url, route.request.method, phase['value'], ORIGINS[target]):
                            await route.continue_()
                        else:
                            await route.abort()
                    await context.route('**/*', guard)
                    page = await context.new_page()
                    page.set_default_timeout(15000)
                    await page.goto(START[target], wait_until='domcontentloaded')
                    await detect_block(page)
                    if target == 'kfront':
                        await page.locator('input[name="loginId"]').fill(os.environ['KFRONT_LOGIN_ID'])
                        await page.locator('input[name="password"]').fill(os.environ['KFRONT_PASSWORD'])
                        await page.get_by_role('button', name='ログイン', exact=True).click()
                        await page.locator('a[href="/rlroot/CM_0012_Logout"]').wait_for()
                        phase['value'] = 'search'
                        await page.locator('a[href="#tccSideMenu"]').click()
                        await page.get_by_role('link', name='申込結果照会', exact=True).click()
                        await page.get_by_role('button', name='検索', exact=True).click()
                        await page.get_by_role('button', name='csv出力', exact=True).wait_for()
                        async with page.expect_download(timeout=20000) as info:
                            await page.get_by_role('button', name='csv出力', exact=True).click()
                        download = await info.value
                        from pathlib import Path
                        data = Path(await download.path()).read_bytes()
                        await download.delete()
                        for enc in ('utf-8-sig','cp932'):
                            try:
                                rows = list(csv.reader(io.StringIO(data.decode(enc))))
                                break
                            except UnicodeDecodeError:
                                continue
                        else:
                            raise ValueError('encoding')
                        out[target] = {'csvHeaders': rows[0], 'dataRows': len(rows)-1}
                    else:
                        await page.locator('input[name="kaishaCd"]').fill(os.environ['COLLECT_COMPANY_CODE'])
                        await page.locator('input[name="userId"]').fill(os.environ['COLLECT_USER_ID'])
                        await page.locator('input[name="password"]').fill(os.environ['COLLECT_PASSWORD'])
                        await page.locator('input[name="forward_login"]').click()
                        menu = page.get_by_role('button', name='■請求先顧客情報管理', exact=True)
                        await menu.wait_for()
                        phase['value'] = 'search'
                        await menu.click()
                        await page.get_by_role('button', name='個別登録', exact=True).click()
                        await page.get_by_role('button', name='登録', exact=True).wait_for()
                        phase['value'] = 'read'
                        out[target] = {'blankFormControls': await page.locator('input,select,button').evaluate_all('''es=>es.map(e=>({tag:e.tagName,type:e.type,name:e.name,id:e.id,maxLength:e.maxLength,label:(e.closest('tr')?.querySelector('th')?.innerText||'').trim(),options:e.tagName==='SELECT'?[...e.options].map(o=>({value:o.value,label:o.text})):undefined}))''')}
                finally:
                    await browser.close()
        except Exception:
            out[target] = {'code': 'inspection_failed', 'stage': phase['value']}
    print('STEP_SCHEMA_CHECK='+json.dumps(out, ensure_ascii=False), flush=True)

if __name__ == '__main__':
    asyncio.run(run())
