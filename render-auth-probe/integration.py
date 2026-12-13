"""STEP production tasks. Bank data stays in process memory and is never returned."""
import asyncio
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from probe import async_playwright, ORIGINS, START, ProbeStop, detect_block, missing_keys, request_allowed


def norm(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value)))


def iso(value):
    value = re.sub(r'\s+', ' ', value.strip())
    if not value:
        return ''
    for fmt in ('%Y/%m/%d %H:%M:%S', '%Y/%m/%d %H:%M', '%Y/%m/%d'):
        try:
            d = datetime.strptime(value, fmt).replace(tzinfo=ZoneInfo('Asia/Tokyo'))
            return d.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        except ValueError:
            continue
    raise ProbeStop('csv_layout_unverified')


@dataclass(repr=False)
class Application:
    code: str
    name: str
    status: str
    submitted_at: str
    bank: dict = field(default_factory=dict, repr=False)

    @property
    def id(self):
        return '|'.join((self.code, self.submitted_at, self.status))

    def public(self):
        return {'code': self.code, 'name': self.name, 'status': self.status, 'submittedAt': self.submitted_at}


def bank_from_cells(bank_cell, account_cell, holder_cell):
    bank_cell = unicodedata.normalize('NFKC', bank_cell)
    account_cell = unicodedata.normalize('NFKC', account_cell)
    bank_codes = re.findall(r'(?<!\d)\d{4}(?!\d)', bank_cell)
    branches = re.findall(r'(?<!\d)\d{3}(?!\d)', bank_cell)
    numbers = re.findall(r'(?<!\d)\d{7}(?!\d)', account_cell)
    # Kfront renders the deposit type as the bank-standard numeric code above the account number.
    # Accept only the two verified Collect types; do not infer unsupported types.
    kinds = [k for k in ('普通', '当座') if k in account_cell]
    lines=[v.strip() for v in account_cell.splitlines() if v.strip()]
    numeric_kind=lines[0] if len(lines)==2 and lines[0] in ('1','2') and re.fullmatch(r'\d{7}',lines[1]) else None
    if numeric_kind and not kinds:
        kinds=['普通' if numeric_kind=='1' else '当座']
    if len(bank_codes)!=1 or len(branches)!=1 or len(numbers)!=1 or len(kinds)!=1 or not holder_cell.strip():
        return {}
    return {'bank':bank_codes[0], 'branch':branches[0], 'number':numbers[0], 'kind':'1' if kinds[0]=='普通' else '2', 'holder':holder_cell.strip()}


def parse_screen_row(cells):
    if len(cells)!=15:
        raise ProbeStop('csv_layout_unverified')
    code = unicodedata.normalize('NFKC', cells[6]).strip()
    name, status = cells[7].strip(), cells[2].strip()
    if not re.fullmatch(r'\d{1,10}', code) or not name:
        raise ProbeStop('csv_layout_unverified')
    at=iso(cells[1])
    if status in ('正常完了','完了') and not at:
        raise ProbeStop('csv_layout_unverified')
    return Application(code,name,status,at,bank_from_cells(cells[3],cells[4],cells[5]))


async def context_for(browser,target,phase):
    context = await browser.new_context(accept_downloads=False, ignore_https_errors=False)
    async def guard(route):
        request=route.request
        allowed=request_allowed(request.url,request.method,phase['value'],ORIGINS[target])
        # Only the explicit customer-create click can send an account-bearing POST.
        if phase['value']=='register':
            allowed=request.url.startswith(ORIGINS['collect']+'/kaisyu/') and request.method in ('GET','HEAD','POST')
        if allowed:
            await route.continue_()
        else:
            await route.abort()
    await context.route('**/*',guard)
    page=await context.new_page()
    page.set_default_timeout(20000)
    return context,page


async def kfront_applications(browser,trace=None):
    phase={'value':'login'}
    context,page=await context_for(browser,'kfront',phase)
    try:
        if trace is not None: trace['step']='login_page'
        await page.goto(START['kfront'],wait_until='domcontentloaded')
        await detect_block(page)
        await page.locator('input[name="loginId"]').fill(os.environ['KFRONT_LOGIN_ID'])
        await page.locator('input[name="password"]').fill(os.environ['KFRONT_PASSWORD'])
        await page.get_by_role('button',name='ログイン',exact=True).click()
        try:
            await page.locator('a[href="/rlroot/CM_0012_Logout"]').wait_for()
        except Exception:
            await detect_block(page)
            raise ProbeStop('login_not_confirmed') from None
        if trace is not None: trace['step']='open_inquiry'
        phase['value']='search'
        await page.locator('a[href="#tccSideMenu"]').click()
        await page.get_by_role('link',name='申込結果照会',exact=True).click()
        await page.wait_for_load_state('load')
        if trace is not None: trace['step']='search'
        await page.get_by_role('button',name='検索',exact=True).click()
        await page.get_by_role('button',name='csv出力',exact=True).wait_for()
        if trace is not None: trace['step']='search_idle'
        await page.wait_for_load_state('domcontentloaded')
        await detect_block(page)
        headers=await page.get_by_role('columnheader').all_text_contents()
        joined=norm(' '.join(headers))
        if not all(label in joined for label in ('項目1','項目2')):
            joined=norm(await page.locator('body').inner_text())
        if not all(label in joined for label in ('項目1','項目2')):
            raise ProbeStop('csv_layout_unverified')
        read_rows="rs=>rs.filter(r=>r.querySelectorAll(':scope > td').length===15).map(r=>[...r.querySelectorAll(':scope > td')].map(c=>c.innerText))"
        await page.wait_for_function("[...document.querySelectorAll('tr')].some(r=>r.querySelectorAll(':scope > td').length===15)")
        if trace is not None: trace['step']='read_pages'
        result=[]
        seen=set()
        for n in range(1,101):
            rows=await page.get_by_role('row').evaluate_all(read_rows)
            signature=tuple((r[1],r[2],r[6],r[7]) for r in rows)
            if not rows or signature in seen:
                raise ProbeStop('pagination_not_confirmed')
            seen.add(signature)
            result.extend(parse_screen_row(r) for r in rows)
            if len(result)>3000:
                raise ProbeStop('pagination_not_confirmed')
            next_button=page.get_by_role('button',name=str(n+1),exact=True)
            if await next_button.count()==0 or not await next_button.is_enabled():
                body=await page.locator('body').inner_text()
                declared=re.findall(r'(?:全\s*(\d+)\s*件|(\d+)\s*件中)',body)
                if declared and any(int(a or b)!=len(result) for a,b in declared):
                    raise ProbeStop('pagination_not_confirmed')
                return result
            await next_button.click()
            await page.wait_for_load_state('domcontentloaded')
            await page.wait_for_function('''old=>JSON.stringify([...document.querySelectorAll('tr')].filter(r=>r.querySelectorAll(':scope > td').length===15).map(r=>{const c=[...r.querySelectorAll(':scope > td')];return [c[1].innerText,c[2].innerText,c[6].innerText,c[7].innerText]}))!==JSON.stringify(old)''',arg=[list(v) for v in signature])
            await detect_block(page)
        raise ProbeStop('pagination_not_confirmed')
    except Exception as error:
        if trace is not None:
            trace['errorKind']=type(error).__name__
            trace['controls']={label:await page.get_by_role('button',name=label,exact=True).count() for label in ('ログイン','検索','csv出力')}
            body=await page.locator('body').inner_text()
            trace['tokens']=[v for v in ('システムエラー','検索条件','ありません','該当','日付','期間','入力','ログイン','項目1','項目2','検索結果') if v in body]
            trace['rows']=await page.locator('tr').evaluate_all("rs=>rs.filter(r=>r.querySelectorAll(':scope > td').length===15).length")
            trace['fields']=await page.locator('input,select').evaluate_all("es=>es.filter(e=>e.getClientRects().length).map(e=>({name:e.name,id:e.id,type:e.type,empty:!e.value,disabled:e.disabled,checked:e.type==='checkbox'?e.checked:undefined}))")
        raise
    finally:
        await context.close()


async def registration_snapshot(trace=None):
    at=datetime.now(timezone.utc).isoformat()
    trace={} if trace is None else trace
    if missing_keys('kfront',os.environ):
        return {'code':'credentials_missing','checkedAt':at}
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            try:
                applications=await load_applications(browser,trace)
                return {'code':'snapshot_confirmed','checkedAt':at,'source':'screen','applications':[a.public() for a in applications]}
            finally:
                await browser.close()
    except ProbeStop as e:
        return {'code':e.code,'checkedAt':at}
    except Exception:
        return {'code':'browser_or_site_error','checkedAt':at}


async def collect_login(page,phase):
    phase['value']='login'
    phase['step']='login'
    await page.goto(START['collect'],wait_until='domcontentloaded')
    await detect_block(page)
    await page.locator('input[name="kaishaCd"]').fill(os.environ['COLLECT_COMPANY_CODE'])
    await page.locator('input[name="userId"]').fill(os.environ['COLLECT_USER_ID'])
    await page.locator('input[name="password"]').fill(os.environ['COLLECT_PASSWORD'])
    await page.locator('input[name="forward_login"]').click()
    menu=page.get_by_role('button',name='■請求先顧客情報管理',exact=True)
    try:
        await menu.wait_for()
    except Exception:
        await detect_block(page)
        raise ProbeStop('login_not_confirmed') from None
    phase['value']='search'
    phase['step']='menu'
    await menu.click()


async def find_customer(page,phase,code):
    phase['value']='search'
    phase['step']='search_fields'
    await page.locator('#searchKokyakuNo').fill(code)
    await page.locator('#matchTypeKokyakuNo').select_option('2')
    await page.get_by_role('checkbox').check()
    phase['step']='search_submit'
    await page.get_by_role('button',name='検索',exact=True).click()
    await page.wait_for_load_state('domcontentloaded')
    await page.wait_for_function("document.body.innerText.includes('入力した検索条件にあうデータがありません') || [...document.querySelectorAll('input,button')].some(e=>(e.innerText||e.value||'').trim()==='ダウンロード')")
    await detect_block(page)
    body=await page.locator('body').inner_text()
    if '入力した検索条件にあうデータがありません' in body:
        return 0
    phase['step']='search_results'
    await page.get_by_role('button',name='ダウンロード',exact=True).wait_for()
    rows=page.get_by_role('row')
    matches=await rows.evaluate_all('''(rs,code)=>rs.flatMap((r,i)=>{const c=r.querySelectorAll(':scope > td');if(c.length!==12)return [];const m=c[1].innerText.trim().match(/^(\\d{1,15})(?:\\s|[^\\d]|$)/);return m&&m[1]===code?[i]:[]})''',code)
    count=len(matches)
    if count==1:
        phase['step']='detail_button'
        await rows.nth(matches[0]).get_by_role('button',name='詳細',exact=True).click()
        await page.wait_for_load_state('domcontentloaded')
        await detect_block(page)
        phase['step']='detail_page'
        await page.get_by_text('A1150',exact=False).first.wait_for()
        if 'A1150' not in await page.locator('body').inner_text():
            raise ProbeStop('browser_or_site_error')
    elif count==0:
        # No explicit empty result means absence has not been established.
        raise ProbeStop('browser_or_site_error')
    return count


def single_code(text,length):
    codes=re.findall(r'(?<!\d)\d{'+str(length)+r'}(?!\d)',unicodedata.normalize('NFKC',text))
    return codes[0] if len(codes)==1 else ''


async def detail_matches(page,student,account):
    # Read only rendered field values; do not export or persist this mapping.
    data=await page.locator('tr').evaluate_all('''rs=>rs.map(r=>({label:[...r.querySelectorAll(':scope > th')].at(-1)?.innerText||'',text:[...r.querySelectorAll(':scope > td')].map(e=>e.innerText).join(' ')}))''')
    values={norm(r['label']).lstrip('*＊'):r['text'].strip() for r in data if r['label']}
    async def value(field,labels):
        locator=page.locator('#'+field)
        if await locator.count()==1:
            tag=await locator.evaluate('(e)=>e.tagName')
            return await locator.input_value() if tag in ('INPUT','SELECT','TEXTAREA') else await locator.inner_text()
        for label in labels:
            if label in values:
                return values[label]
        return ''
    code=await value('kokyakuNo',('請求先顧客番号',))
    name=await value('kokyakuName',('請求先顧客名',))
    if norm(code)!=student['code'] or norm(name)!=norm(student['name']):
        return 'name_mismatch'
    bank=await value('kinyukikanCd',('金融機関コード','金融機関名'))
    branch=await value('shitenCd',('支店コード','支店名'))
    # A1150 renders bank/branch names with their codes; require one unambiguous code.
    bank=single_code(bank,4)
    branch=single_code(branch,3)
    number=await value('kouzaNo',('口座番号',))
    kind=await value('kouzaSyubetu',('口座種別','預金種目'))
    holder=await value('kouzaMeiginin',('口座名義人（カナ）','口座名義人(カナ)','口座名義人'))
    if not all((bank,branch,number,kind,holder)):
        return 'unverified'
    if norm(kind) in ('普通','当座'):
        kind='1' if norm(kind)=='普通' else '2'
    matches=norm(bank)==account['bank'] and norm(branch)==account['branch'] and norm(number)==account['number'] and norm(kind)==account['kind'] and norm(holder)==norm(account['holder'])
    return 'confirmed_existing' if matches else 'account_mismatch'


async def load_applications(browser,trace=None):
    # At most one fresh-session recovery for a UI/network exception after login.
    # Explicit authentication/verification/layout failures are never retried.
    for attempt in range(2):
        try:
            if trace is not None: trace['attempt']=attempt+1
            return await kfront_applications(browser,trace)
        except ProbeStop:
            raise
        except Exception:
            if attempt:
                raise


def half_kana(text):
    conversion={unicodedata.normalize('NFKC',chr(c)):chr(c) for c in range(0xff61,0xffa0)}
    for c in range(0xff66,0xff9e):
        for mark in ('ﾞ','ﾟ'):
            normalized=unicodedata.normalize('NFKC',chr(c)+mark)
            if len(normalized)==1:
                conversion[normalized]=chr(c)+mark
    return ''.join(conversion.get(c,c) for c in unicodedata.normalize('NFKC',text))


async def register_customer(page,phase,student,account):
    phase['value']='search'
    await page.get_by_role('button',name='個別登録',exact=True).click()
    await page.get_by_role('button',name='登録',exact=True).wait_for()
    for field,value in (('kokyakuNo',student['code']),('kokyakuName',student['name']),('kokyakuNameKana',half_kana(student['kana'])),('kinyukikanCd',account['bank']),('shitenCd',account['branch']),('kouzaNo',account['number']),('kouzaMeiginin',half_kana(account['holder']))):
        locator=page.locator('#'+field)
        limit=await locator.get_attribute('maxlength')
        if limit and int(limit)>=0 and len(value)>int(limit):
            raise ProbeStop('invalid_input')
        await locator.fill(value)
    await page.locator('#kouzaSyubetu').select_option(account['kind'])
    await page.get_by_role('radio',name='個別請求',exact=True).check()
    # No fixed amount, invoices, debit requests, transfers, or mail options are created.
    if await page.locator('#kingaku').input_value():
        raise ProbeStop('invalid_input')
    phase['value']='register'
    async def dialog_handler(dialog):
        if dialog.type=='confirm':
            await dialog.accept()
        else:
            await dialog.dismiss()
    page.on('dialog',dialog_handler)
    await page.get_by_role('button',name='登録',exact=True).click()
    await page.wait_for_load_state('domcontentloaded')
    phase['value']='read'
    await detect_block(page)


async def reconcile_one(browser,student,application,allow_registration):
    base={k:student[k] for k in ('code','name','applicationId')}
    account=application.bank
    if not account:
        return {**base,'status':'invalid_bank_data'}
    if account['bank']=='9900':
        return {**base,'status':'unsupported_bank'}
    attempted=False
    diagnostic={}
    for attempt in range(2):
        phase={'value':'login'}
        context,page=await context_for(browser,'collect',phase)
        try:
            await collect_login(page,phase)
            count=await find_customer(page,phase,student['code'])
            if count>1:
                return {**base,'status':'duplicate'}
            if count==1:
                status=await detail_matches(page,student,account)
                if status=='confirmed_existing' and attempted:
                    status='registered_confirmed'
                result={**base,'status':status}
                if status in ('name_mismatch','unverified'):
                    result['_schema']=await page.locator('tr').evaluate_all(r'''rs=>rs.map(r=>({labels:[...r.querySelectorAll(':scope > th')].map(e=>e.innerText.trim()).filter(s=>s.length<40&&!/\d/.test(s)),cells:r.querySelectorAll(':scope > td').length,fields:[...r.querySelectorAll(':scope > td input,:scope > td select')].map(e=>({tag:e.tagName,id:e.id,name:e.name,type:e.type}))})).filter(r=>r.labels.length)''')
                return result
            if attempted:
                # Do not repeat a create after an uncertain response in this run.
                return {**base,'status':'registration_unconfirmed'}
            if not allow_registration:
                return {**base,'status':'unverified'}
            if not student.get('kana'):
                return {**base,'status':'kana_required'}
            attempted=True
            await register_customer(page,phase,student,account)
            # A new authenticated session performs the post-registration search.
        except ProbeStop as error:
            diagnostic={'stage':phase.get('step',phase['value']),'errorKind':error.code}
            if error.code in ('verification_or_access_denied','login_not_confirmed'):
                return {**base,'status':'unverified'}
        except Exception as error:
            diagnostic={'stage':phase.get('step',phase['value']),'errorKind':type(error).__name__}
            try:
                diagnostic['controls']={label:await page.get_by_role('button',name=label,exact=True).count() for label in ('検索','詳細','ダウンロード')}
                diagnostic['screens']=re.findall(r'\bA\d{4}\b',await page.locator('body').inner_text())[:3]
            except Exception:
                pass
        finally:
            await context.close()
    return {**base,'status':'registration_unconfirmed' if attempted else 'unverified','_diagnostic':diagnostic}


async def collect_reconciliation(run_id,students,allow_registration=True):
    at=datetime.now(timezone.utc).isoformat()
    trace={'step':'start'}
    if not isinstance(students,list) or len(students)>100 or not isinstance(run_id,str):
        return {'code':'invalid_input','checkedAt':at}
    try:
        seen=set()
        for s in students:
            if not re.fullmatch(r'\d{1,10}',s['code']) or s['code'] in seen or not isinstance(s['name'],str) or len(s['name'])>150:
                return {'code':'invalid_input','checkedAt':at}
            seen.add(s['code'])
        if missing_keys('kfront',os.environ) or missing_keys('collect',os.environ):
            return {'code':'credentials_missing','checkedAt':at}
        if not 8<=datetime.now(ZoneInfo('Asia/Tokyo')).hour<22:
            return {'code':'collect_unavailable','checkedAt':at}
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(headless=True)
            try:
                applications=await load_applications(browser,trace)
                trace['step']='collect'
                result=[]
                for student in students:
                    matches=[a for a in applications if a.id==student['applicationId'] and a.code==student['code'] and a.status in ('正常完了','完了')]
                    base={k:student[k] for k in ('code','name','applicationId')}
                    if len(matches)!=1:
                        result.append({**base,'status':'duplicate' if len(matches)>1 else 'not_completed'})
                    elif norm(matches[0].name)!=norm(student['name']):
                        result.append({**base,'status':'name_mismatch'})
                    else:
                        result.append(await reconcile_one(browser,student,matches[0],allow_registration))
                return {'code':'collect_checked','checkedAt':at,'students':result}
            finally:
                await browser.close()
    except ProbeStop as error:
        return {'code':error.code,'checkedAt':at,'_trace':trace}
    except Exception as error:
        return {'code':'browser_or_site_error','checkedAt':at,'_trace':{**trace,'errorKind':type(error).__name__}}
