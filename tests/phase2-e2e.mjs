import {createRequire} from 'node:module'
import {resolve} from 'node:path'
const require=createRequire(new URL('../frontend/package.json',import.meta.url))
const {chromium,expect}=require('@playwright/test')
const base=process.env.EASYSTOCK_URL || 'http://127.0.0.1:5000'
const photoDir=process.env.EASYSTOCK_TEST_PHOTOS
if(!photoDir) throw new Error('Use scripts/smoke_phase2.py to prepare the isolated demo and test pictures.')
const executable=process.env.CHROMIUM_EXECUTABLE_PATH
const browser=await chromium.launch(executable?{executablePath:executable,args:['--no-sandbox','--disable-dev-shm-usage']}:{})

const page=await browser.newPage({viewport:{width:1310,height:850},locale:'uk-UA'})
page.setDefaultTimeout(10000)
try {
  const failures=[]
  page.on('pageerror',error=>failures.push(error.message))
  const button=name=>page.getByRole('button',{name,exact:true})
  const link=name=>page.getByRole('link',{name,exact:true})
  const dialog=()=>page.getByRole('dialog')
  const status=text=>expect(page.locator('.page-heading .badge')).toHaveText(text)
  const product='USB-C хаб 6-в-1'
  const barcode='04820000123456'

  await page.goto(base)
  await button('Адміністратор').click()
  await button('Увійти в систему').click()
  await expect(page.getByRole('heading',{name:'Огляд складу'})).toBeVisible()
  await link('Комірки').click()
  await button('Додати комірку').click()
  await dialog().getByLabel('Код зони').fill('A')
  await dialog().getByLabel('Код комірки').fill('A-01')
  await dialog().getByRole('button',{name:'Зберегти комірку'}).click()
  await expect(page.getByRole('cell',{name:'A-01'})).toBeVisible()

  await link('Товари').click()
  const demoThumbnail=page.locator('.products-table tbody tr').filter({hasText:'SSD Kingston A400 480 GB'}).locator('img')
  await expect(demoThumbnail).toBeVisible()
  await expect.poll(()=>demoThumbnail.evaluate(img=>img.naturalWidth)).toBeGreaterThan(0)
  await button(product).click()
  const demoPreview=page.getByRole('img',{name:'Фото товару: '+product})
  await expect(demoPreview).toBeVisible()
  await expect.poll(()=>demoPreview.evaluate(img=>img.naturalWidth)).toBeGreaterThan(0)
  await button('Редагувати').click()
  await dialog().getByLabel('Штрихкод', {exact:false}).fill(barcode)
  await dialog().getByRole('button',{name:'Зберегти'}).click()
  await expect(dialog()).toHaveCount(0)
  const gallery=page.locator('.phase-gallery')
  const addPhoto=gallery.locator('summary')
  async function upload(name,label) {
    if(!(await gallery.locator('details').evaluate(el=>el.open))) await addPhoto.click()
    await gallery.locator('input[type=file]').setInputFiles(resolve(photoDir,name))
    await gallery.getByLabel('Підпис до фото').fill(label)
    await gallery.getByRole('button',{name:'Завантажити фото'}).click()
    await expect(gallery.getByRole('img',{name:label})).toBeVisible()
    await expect.poll(()=>gallery.getByRole('img',{name:label}).evaluate(img=>img.naturalWidth)).toBeGreaterThan(0)
  }
  await upload('front.png','Вигляд спереду')
  await upload('back.png','Задня панель')
  await button('Зробити головним').click()
  await expect(gallery.getByText('Головне фото',{exact:true})).toBeVisible()
  const imageId=await gallery.getByRole('img',{name:'Задня панель'}).getAttribute('src')
  await link('Товари').click()
  await page.getByRole('textbox',{name:'Пошук товарів'}).fill(barcode)
  await expect(page.locator('.products-table tbody tr')).toHaveCount(1)
  await expect(page.locator('.products-table img')).toHaveAttribute('src',imageId+'?size=thumb')

  async function startOrder(kind,units) {
    await link('Замовлення').click()
    await button('Нове замовлення').click()
    const d=dialog()
    await d.getByLabel('Вид замовлення').selectOption(kind)
    if(kind==='purchase') await d.getByLabel('Постачальник').selectOption({index:1})
    if(kind==='sale') await d.getByRole('textbox',{name:'Клієнт',exact:true}).fill('Перевірка інтерфейсу')
    await d.getByLabel('Штрихкод для додавання').fill(barcode)
    await d.getByRole('button',{name:'Додати за кодом'}).click()
    await expect(d.getByLabel('Товар 1')).not.toHaveValue('')
    await d.getByLabel('Кількість 1').fill(String(units))
    return d
  }
  async function create(d) {
    await d.getByRole('button',{name:'Створити замовлення'}).click()
    await status('Відкрито')
  }
  async function action(name,done,fill) {
    await button(name).click()
    const d=dialog()
    if(fill) await fill(d)
    await d.getByRole('button',{name:'Підтвердити',exact:true}).click()
    await expect(d).toHaveCount(0)
    await status(done)
  }
  await create(await startOrder('purchase',4))
  const delivery=lot=>async d=>{
    await d.getByLabel('Кількість',{exact:true}).fill('2')
    await d.getByRole('combobox',{name:'Комірка',exact:true}).selectOption({label:'A / A-01'})
    await d.getByLabel('Номер партії',{exact:false}).fill(lot)
  }
  await action('Прийняти','Частково прийнято',delivery('BROWSER-A'))
  await action('Прийняти','Прийнято',delivery('BROWSER-B'))
  const sale=await startOrder('sale',2)
  await sale.getByLabel('Джерело резерву',{exact:false}).selectOption({label:'A / A-01 · Партія BROWSER-A · вільно 2'})
  await create(sale)
  await action('Зарезервувати','Зарезервовано')
  await action('Підтвердити комплектування','Скомплектовано')
  await action('Відвантажити','Відвантажено')
  await action('Оформити повернення','Частково повернено')
  await action('Оформити повернення','Повернено')
  await link(product).click()
  await expect(page.locator('.stock-number')).toContainText('4')
  await page.getByLabel('Фільтр за партією').fill('BROWSER-A')
  await button('Знайти в історії').click()
  const history=page.locator('.phase-section').filter({has:page.getByRole('heading',{name:'Історія партій'})})
  await expect(history.locator('tbody tr')).toHaveCount(4)
  await expect(history.getByText('Відвантаження',{exact:true})).toBeVisible()

  await page.setViewportSize({width:390,height:844})
  await button('Відкрити меню').click()
  await link('Замовлення').click()
  await expect(page.getByRole('heading',{name:'Замовлення',exact:true})).toBeVisible()
  await expect(button('Нове замовлення')).toBeVisible()
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  if(failures.length) throw new Error(failures.join('\n'))
  console.log('PASS: Chromium — photos, barcode search, partial delivery, reservation, picking, shipment, return, lot history and mobile navigation.')
} catch (error) {
  console.error((await page.locator('body').ariaSnapshot()).slice(-4500))
  throw error
} finally {
  await browser.close()
}
