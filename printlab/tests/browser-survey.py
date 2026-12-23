"""Isolated UI checks: Python Playwright, Pillow, Chromium; optional WebKit.
Run after npm run build. Never opens a real collection database.
"""
import io, json, os, pathlib, subprocess, tempfile, time, uuid
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright, expect
ROOT=pathlib.Path(__file__).resolve().parents[1]
PORT=int(os.environ.get('PRINTLAB_BROWSER_PORT','3094')); ORIGIN=f'http://127.0.0.1:{PORT}'
API=ORIGIN+'/api/research?action='
with tempfile.TemporaryDirectory(prefix='printlab-browser-') as data, sync_playwright() as pw:
    process=subprocess.Popen(['node','node_modules/next/dist/bin/next','start','-H','127.0.0.1','-p',str(PORT)],cwd=ROOT,env={**os.environ,'NEXT_TELEMETRY_DISABLED':'1','PRINTLAB_DATA_DIR':data,'PRINTLAB_ORIGIN':ORIGIN,'PRINTLAB_LOCAL_NO_AUTH':'1'},stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    req=pw.request.new_context(extra_http_headers={'Origin':ORIGIN})
    try:
        for _ in range(80):
            try:
                r=req.get(API+'workspace',timeout=1000)
                if r.ok: break
            except Exception: pass
            time.sleep(.15)
        else: raise RuntimeError('Test server not available')
        ws=r.json(); study=ws['study']['id']; print_ids=[]
        for i in range(8):
            image=Image.new('RGB',(480,280) if i%2 else (280,480),('#7255bc' if i%2 else '#4e789f')); ImageDraw.Draw(image).text((20,20),f'Test {i}',fill='white'); buf=io.BytesIO();image.save(buf,'PNG')
            r=req.post(API+'add',multipart={'title':f'Тестовый принт {i}','image':{'name':'fixture.png','mimeType':'image/png','buffer':buf.getvalue()}});assert r.ok,r.text();print_ids.append(r.json()['id'])
        r=req.post(API+'settings',data={**ws['study'],'status':True,'printLimit':8});assert r.ok,r.text()
        url=ORIGIN+f'/survey?id={study}'
        def click(page,label): page.get_by_role('button',name=label,exact=True).click()
        def start(page):
            page.goto(url);click(page,'Начать опрос');click(page,'Мужчина');click(page,'25–34');click(page,'Москва');click(page,'Продолжить');expect(page.get_by_role('heading',name='За сколько вы купили свою последнюю футболку?')).to_be_visible()
        def order(page): return page.locator('.short-print-title').all_text_contents()
        def gallery(page): expect(page.get_by_role('heading',name='Какие принты вы бы выбрали?')).to_be_visible();expect(page.get_by_role('checkbox')).to_have_count(8)
        def assert_fit(page): assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        runs=[('Chromium',pw.chromium,{'executable_path':os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),'args':['--no-sandbox']})]
        if os.path.exists(pw.webkit.executable_path):runs.append(('WebKit',pw.webkit,{'executable_path':pw.webkit.executable_path}))
        else: print('WEBKIT_UNAVAILABLE',flush=True)
        for engine,launcher,opts in runs:
            with launcher.launch(**opts) as browser:
                for width in [1280,320,390]:
                    ctx=browser.new_context(viewport={'width':width,'height':760},has_touch=width<500,is_mobile=width<500,accept_downloads=True)
                    page=ctx.new_page();start(page);click(page,'Продолжить');expect(page.locator('.error[role=alert]')).to_contain_text('Выберите стоимость');click(page,'3 500–4 999 ₽');click(page,'Продолжить');gallery(page);assert_fit(page)
                    original=order(page); checks=page.get_by_role('checkbox');first=checks.nth(0);first.focus();first.press('Space');expect(first).to_be_checked()
                    for i in range(1,5): checks.nth(i).check()
                    expect(page.get_by_text('Выбрано 5 из 5')).to_be_visible();checks.nth(5).click();expect(checks.nth(5)).not_to_be_checked();expect(page.locator('.error[role=alert]')).to_contain_text('не более 5')
                    # The checkbox is positioned over the image, and its click must not open the lightbox.
                    c=first.bounding_box();img=page.locator('.short-print-image').first.bounding_box();assert c['x']>=img['x'] and c['y']>=img['y'] and c['x']<img['x']+img['width']/2 and c['y']<img['y']+img['height']/2
                    expect(page.get_by_role('dialog')).not_to_be_visible();button=page.get_by_role('button',name=f'Увеличить: {original[-1]}');button.scroll_into_view_if_needed();scroll=page.evaluate('scrollY');button.click();expect(page.get_by_role('dialog')).to_be_visible();page.get_by_role('button',name='Закрыть просмотр').click();expect(page.get_by_role('dialog')).not_to_be_visible();expect(button).to_be_focused();assert abs(page.evaluate('scrollY')-scroll)<3
                    click(page,'Назад');expect(page.get_by_role('button',name='3 500–4 999 ₽')).to_have_attribute('aria-pressed','true');page.reload();expect(page.get_by_role('button',name='3 500–4 999 ₽')).to_have_attribute('aria-pressed','true');click(page,'Продолжить');gallery(page);assert order(page)==original;expect(page.get_by_text('Выбрано 5 из 5')).to_be_visible();page.reload();gallery(page);assert order(page)==original
                    checks=page.get_by_role('checkbox');checks.nth(0).uncheck();checks.nth(5).check();click(page,'Ни один принт не подходит');expect(page.get_by_text('Выбрано 0 из 5')).to_be_visible();checks.nth(0).check();expect(page.get_by_role('button',name='Ни один принт не подходит')).to_have_attribute('aria-pressed','false')
                    if width==320:click(page,'Ни один принт не подходит');click(page,'Продолжить')
                    else:click(page,'Продолжить');expect(page.get_by_role('heading',name='Сколько вы готовы заплатить?')).to_be_visible();click(page,'5 000–6 499 ₽');click(page,'Продолжить')
                    expect(page.get_by_role('heading',name='Хотите что-то добавить?')).to_be_visible();click(page,'Отправить ответы');expect(page.get_by_role('heading',name='Спасибо за ваше мнение!')).to_be_visible();page.reload();expect(page.get_by_role('heading',name='Спасибо за ваше мнение!')).to_be_visible();ctx.close();print(f'{engine} {width}px: gallery, limit, checkbox, zoom, reload, back, answer, idempotency OK',flush=True)
                ctx=browser.new_context();page=ctx.new_page();attempt=str(uuid.uuid4());sel=req.post(API+'selection',data={'study':study,'id':attempt}).json()['prints'];prior={'id':attempt,'step':'gallery','gender':'male','age':'25-34','city':'moscow','selected':[sel[0]['id']],'none':False,'price':'','amount':'','comment':''};page.goto(url);page.evaluate('(x)=>sessionStorage.setItem(x[0], JSON.stringify(x[1]))',[f'printlab-draft-v4-{study}',prior]);page.reload();expect(page.get_by_role('heading',name='За сколько вы купили свою последнюю футболку?')).to_be_visible();click(page,'Не помню');click(page,'Продолжить');gallery(page);assert order(page)==[p['title'] for p in sel];expect(page.get_by_text('Выбрано 1 из 5')).to_be_visible();ctx.close()
                ctx=browser.new_context();page=ctx.new_page();page.goto(url+'&preview=1');click(page,'Начать опрос');click(page,'Женщина');click(page,'25–34');click(page,'Москва');click(page,'Продолжить');click(page,'Не покупал(а)');click(page,'Продолжить');gallery(page);before=order(page);page.reload();gallery(page);assert order(page)==before;click(page,'Ни один принт не подходит');click(page,'Продолжить');click(page,'Завершить предпросмотр');expect(page.get_by_role('heading',name='Предпросмотр завершён')).to_be_visible();ctx.close();print(f'{engine}: v4 draft and preview OK',flush=True)
        ws=req.get(API+'workspace').json();assert len(ws['submissions'])==3*len(runs);assert all(s['short']['lastPurchasePrice']=='3500-4999' for s in ws['submissions']);assert sum(s['short']['price'] is None for s in ws['submissions'])==len(runs);print('Stored v5 responses and zero-selection verified',flush=True)
        with pw.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox']) as browser:
            ctx=browser.new_context(accept_downloads=True); page=ctx.new_page();page.goto(ORIGIN);page.get_by_role('button',name='Аналитика').click();expect(page.get_by_role('heading',name='Стоимость последней купленной футболки')).to_be_visible();expect(page.get_by_role('heading',name='Максимальная цена за футболку')).to_be_visible();page.get_by_role('button',name='Ответы',exact=False).first.click();expect(page.get_by_role('heading',name='Ответы респондентов')).to_be_visible()
            with page.expect_download() as dl:page.get_by_role('button',name='Выгрузить CSV').click()
            csv=pathlib.Path(dl.value.path()).read_text(encoding='utf-8-sig');assert 'Стоимость последней футболки' in csv and '3 500–4 999 ₽' in csv;print('Analytics and CSV UI verified',flush=True);ctx.close()
    finally:
        req.dispose();process.terminate();process.wait(timeout=10)
