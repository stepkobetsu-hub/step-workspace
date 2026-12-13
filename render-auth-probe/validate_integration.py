"""Explicit read-only deployment validation; never imported by normal task registration."""
import asyncio
import json
from integration import (async_playwright, registration_snapshot, collect_reconciliation,
                         context_for, collect_login, find_customer)

async def run():
    trace={}
    snapshot=await registration_snapshot(trace)
    out={'snapshotCode':snapshot['code'],'applicationCount':len(snapshot.get('applications',[]))}
    out['snapshotTrace']=trace
    if snapshot['code']=='snapshot_confirmed':
        students=[{'code':a['code'],'name':a['name'],'applicationId':'|'.join((a['code'],a['submittedAt'],a['status'])),'kana':''} for a in snapshot['applications'] if a['status'] in ('正常完了','完了')]
        result=await collect_reconciliation('validation-read-only',students,allow_registration=False)
        out['collectCode']=result['code']
        out['students']=[{'code':s['code'],'status':s['status']} for s in result.get('students',[])]
    # Schema metadata only; actual text values and input values never leave this process.
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            try:
                phase={'value':'login'}
                context,page=await context_for(browser,'collect',phase)
                await collect_login(page,phase)
                import os
                try:
                    count=await find_customer(page,phase,os.environ['COLLECT_PROBE_CODE'])
                except Exception:
                    out['searchControlSchema']=await page.locator('tr').evaluate_all('''rs=>rs.filter(r=>r.querySelectorAll(':scope > td').length===12).map(r=>({cells:r.querySelectorAll(':scope > td').length,controls:[...r.querySelectorAll('a,button,input')].map(e=>({tag:e.tagName,name:e.name,id:e.id,type:e.type,isNumericText:/^\\d+$/.test(e.innerText?.trim()||''),label:/詳細|検索|戻る/.test(e.innerText||e.value||'')?(e.innerText||e.value):undefined}))}))''')
                    out['searchHeaders']=await page.get_by_role('columnheader').all_text_contents()
                    raise
                if count==1:
                    out['detailSchema']=await page.locator('tr').evaluate_all('''rs=>rs.map(r=>({label:[...r.querySelectorAll(':scope > th')].map(e=>e.innerText).join(' ').trim(),tdCount:r.querySelectorAll(':scope > td').length,fields:[...r.querySelectorAll(':scope > td input,:scope > td select')].map(e=>({tag:e.tagName,id:e.id,name:e.name,type:e.type}))})).filter(r=>r.label)''')
            finally:
                await browser.close()
    except Exception:
        out['detailSchemaCode']='inspection_failed'
    print('STEP_INTEGRATION_VALIDATION='+json.dumps(out,ensure_ascii=False),flush=True)

if __name__=='__main__':
    asyncio.run(run())
