import React, {useRef, useState} from 'react'
import {ArrowLeft, Check, ClipboardCheck, Plus, ScanBarcode, X} from 'lucide-react'
import {allProducts, api, query} from './api'
import {DataState, Empty, ErrorBox, Field, Heading, Modal, PageNav, date, num, useData} from './ui'

const kinds = {purchase:'Закупівля', sale:'Клієнтське замовлення', transfer:'Міжскладське переміщення'}
const statuses = {
  open:'Відкрито', partial:'Частково прийнято', received:'Прийнято', reserved:'Зарезервовано',
  picked:'Скомплектовано', shipped:'Відвантажено', part_returned:'Частково повернено', returned:'Повернено',
  transit:'У дорозі', cancelled:'Скасовано', closed:'Закрито з залишком',
}
const colors = {open:'neutral',partial:'amber',received:'green',reserved:'amber',picked:'amber',
  shipped:'green',part_returned:'amber',returned:'green',transit:'amber',cancelled:'red',closed:'neutral'}
export const inventoryActions = {
  create:'Створення', receive:'Приймання', reserve:'Резервування', pick:'Комплектування', ship:'Відвантаження',
  return:'Повернення', dispatch:'Відправлення', cancel:'Скасування', close:'Закриття',
  writeoff:'Списання', relocate_in:'Розміщено в комірці', relocate_out:'Забрано з комірки',
}
const commands = {
  receive:'Прийняти', reserve:'Зарезервувати', pick:'Підтвердити комплектування', ship:'Відвантажити',
  return:'Оформити повернення', dispatch:'Відправити', cancel:'Скасувати замовлення', close:'Закрити недопоставку',
}
const sequence = {
  purchase:{open:['receive','cancel'],partial:['receive','close']},
  sale:{open:['reserve','cancel'],reserved:['pick','cancel'],picked:['ship','cancel'],shipped:['return'],part_returned:['return']},
  transfer:{open:['dispatch','cancel'],transit:['receive']},
}
const prompts = {
  reserve:'Вільні одиниці буде закріплено за цим замовленням.',
  pick:'Звірте кількість, комірки та номери в таблиці й підтвердьте, що товар зібрано.',
  ship:'Зібраний товар буде списано зі складу за цим замовленням.',
  cancel:'Замовлення буде закрито; його резерв стане доступним для інших операцій.',
  close:'Уже прийнятий товар залишиться на складі. Решта позицій не очікуватиметься.',
  dispatch:'Товар вибуде зі складу. Склад призначення додасть його до залишку після приймання.',
}
const shown = (id) => { location.hash = id ? 'orders/' + id : 'orders' }

function Status({status}) {
  return <span className={'badge ' + colors[status]}><span className="dot"/>{statuses[status]}</span>
}

export function LocationSelect({items, value, onChange, label='Комірка', fallback='Без комірки'}) {
  return <Field label={label}><select value={value} onChange={e=>onChange(e.target.value)}>
    <option value="">{fallback}</option>
    {items.map(location=><option key={location.id} value={location.id}>{location.address}{location.name ? ' · '+location.name : ''}</option>)}
  </select></Field>
}

export function bucketLabel(bucket) {
  return [bucket.location, bucket.lot && 'Партія '+bucket.lot, bucket.serial && 'Серія '+bucket.serial].filter(Boolean).join(' · ')
}

function OrderRow({line,index,products,kind,warehouseId,update,remove}) {
  const refs=useData(
    ()=>kind!=='purchase' && line.product_id ? api('/inventory/'+line.product_id+query({warehouse_id:warehouseId})) : Promise.resolve({items:[]}),
    [kind, line.product_id, warehouseId],
  )
  return <div className="phase-order-row">
    <div className="phase-order-line-heading"><strong>Позиція {index+1}</strong>{remove&&<button type="button" className="icon-button" aria-label={'Видалити позицію '+(index+1)} onClick={remove}><X size={16}/></button>}</div>
    <div className="phase-order-line-fields">
      <Field label={'Товар '+(index+1)}><select value={line.product_id} required onChange={e=>update({product_id:e.target.value,source_bucket_id:''})}>
        <option value="">Виберіть товар</option>
        {products.map(p=><option key={p.id} value={p.id}>{p.sku} · {p.name}</option>)}
      </select></Field>
      <Field label={'Кількість '+(index+1)}><input type="number" min="1" max="1000000000" step="1" required value={line.quantity} onChange={e=>update({quantity:e.target.value})}/></Field>
    </div>
    {kind!=='purchase'&&line.product_id&&<><ErrorBox message={refs.error}/><Field label="Джерело резерву" hint="За потреби виберіть конкретну комірку, партію чи серійний номер.">
      <select disabled={refs.loading} value={line.source_bucket_id} onChange={e=>update({source_bucket_id:e.target.value})}>
        <option value="">Автоматично з доступних залишків</option>
        {!refs.loading&&refs.data?.items.filter(b=>b.id&&b.available).map(b=><option key={b.id} value={b.id}>
          {bucketLabel(b)} · вільно {num(b.available)}
        </option>)}
      </select></Field></>}
  </div>
}

function OrderForm({warehouseId,warehouseName,revision,onClose,onSaved}) {
  const next=useRef(1)
  const blank=()=>({key:next.current++,product_id:'',quantity:'1',source_bucket_id:''})
  const [items,setItems]=useState(()=>[blank()])
  const [form,setForm]=useState({kind:'sale',customer:'',supplier_id:'',destination_id:'',note:''})
  const [barcode,setBarcode]=useState(''), [error,setError]=useState(''), [busy,setBusy]=useState(false)
  const refs=useData(()=>Promise.all([allProducts(warehouseId),api('/suppliers'),api('/transfer-destinations')]),[warehouseId,revision])
  const field=key=>({value:form[key],onChange:e=>setForm({...form,[key]:e.target.value})})
  const update=(key,fields)=>setItems(rows=>rows.map(line=>line.key===key?{...line,...fields}:line))
  function addByBarcode() {
    setError('')
    const product=refs.data?.[0].find(p=>p.barcode===barcode.trim().toUpperCase())
    if(!product){setError('Товар із таким штрихкодом не знайдено.');return}
    const product_id=String(product.id)
    if(items.some(line=>line.product_id===product_id)){setError('Цей товар уже є в замовленні. Змініть його кількість.');return}
    const empty=items.find(line=>!line.product_id)
    if(empty) update(empty.key,{product_id,source_bucket_id:''})
    else if(items.length<50) setItems([...items,{...blank(),product_id}])
    else {setError('Дозволено до 50 позицій.');return}
    setBarcode('')
  }
  async function submit(event) {
    event.preventDefault();setBusy(true);setError('')
    try {
      const order=await api('/orders',{method:'POST',body:{...form,warehouse_id:warehouseId,
        items:items.map(({product_id,quantity,source_bucket_id})=>({product_id,quantity,source_bucket_id}))}})
      onSaved('Замовлення створено.');shown(order.id);onClose()
    } catch(e){setError(e.message)} finally{setBusy(false)}
  }
  return <Modal title="Нове замовлення" onClose={onClose}>
    <form onSubmit={submit}>
      <div className="form-body">
        <p className="muted phase-context">Склад: {warehouseName}</p>
        <ErrorBox message={error}/>
        <Field label="Вид замовлення"><select {...field('kind')}>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></Field>
        <DataState resource={refs}>{([products,suppliers,destinations])=><>
          {form.kind==='sale'&&<Field label="Клієнт"><input required maxLength={150} {...field('customer')} placeholder="Назва організації або ім’я"/></Field>}
          {form.kind==='purchase'&&<Field label="Постачальник"><select required {...field('supplier_id')}><option value="">Оберіть постачальника</option>
            {suppliers.items.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>}
          {form.kind==='transfer'&&<Field label="Склад призначення"><select required {...field('destination_id')}><option value="">Оберіть склад</option>
            {destinations.items.filter(w=>w.id!==warehouseId).map(w=><option key={w.id} value={w.id}>{w.name} · {w.code}</option>)}</select></Field>}
          <div className="phase-inline">
            <Field label="Штрихкод для додавання"><input value={barcode} onChange={e=>setBarcode(e.target.value)} maxLength={64}
              placeholder="Введіть або відскануйте" onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();addByBarcode()}}}/></Field>
            <button className="btn" type="button" disabled={!barcode.trim()} onClick={addByBarcode}><ScanBarcode size={16}/>Додати за кодом</button>
          </div>
          {items.map((line,index)=><OrderRow key={line.key} {...{line,index,products,warehouseId}} kind={form.kind}
            update={fields=>update(line.key,fields)} remove={items.length>1?()=>setItems(items.filter(x=>x.key!==line.key)):null}/>)}
          <button type="button" className="btn phase-add" disabled={items.length>=50} onClick={()=>setItems([...items,blank()])}><Plus size={16}/>Додати позицію</button>
        </>}</DataState>
        <Field label="Примітка"><textarea maxLength={500} {...field('note')}/></Field>
      </div>
      <div className="modal-footer"><button className="btn" type="button" onClick={onClose}>Закрити</button><button className="btn primary" disabled={!refs.data||busy}><Check size={16}/>Створити замовлення</button></div>
    </form>
  </Modal>
}

function OrderAction({order,action,onClose,onSaved}) {
  const purchase=action==='receive'&&order.kind==='purchase'
  const transferred=action==='receive'&&order.kind==='transfer'
  const returning=action==='return'
  const warehouseId=transferred?order.destination_id:order.warehouse_id
  const delivery=purchase||transferred||returning
  const entries=purchase?order.items.filter(line=>line.processed<line.quantity)
    .map(l=>({id:l.id,label:l.sku+' · '+l.product,left:l.quantity-l.processed}))
    :returning?order.items.flatMap(l=>l.allocations.filter(a=>a.returned<a.quantity).map(a=>({
      id:a.id,label:l.sku+' · '+bucketLabel(a),left:a.quantity-a.returned,
    }))):[]
  const [choice,setChoice]=useState(entries[0]?.id || ''), [units,setUnits]=useState('1')
  const [place,setPlace]=useState(returning?'original':''), [lot,setLot]=useState(''), [serials,setSerials]=useState('')
  const [note,setNote]=useState(''), [busy,setBusy]=useState(false), [error,setError]=useState('')
  const refs=useData(()=>delivery ? api('/locations'+query({warehouse_id:warehouseId})) : Promise.resolve({items:[]}),[delivery,warehouseId])
  const entry=entries.find(x=>x.id===Number(choice))
  async function submit(event) {
    event.preventDefault();setError('');setBusy(true)
    const body={revision:order.revision,note}
    if(delivery&&place!=='original') body.location_id=place || null
    if(purchase) Object.assign(body,{line_id:choice,quantity:units,lot,serials:serials.split(/[\n,;]+/).map(s=>s.trim()).filter(Boolean)})
    if(returning) Object.assign(body,{allocation_id:choice,quantity:units})
    try {
      await api('/orders/'+order.id+'/'+action,{method:'POST',body})
      onSaved('Дію збережено.');onClose()
    } catch(e){setError(e.message)}finally{setBusy(false)}
  }
  return <Modal title={commands[action]} onClose={onClose}>
    <form onSubmit={submit}>
      <div className="form-body"><p className="muted phase-context">{order.number} · {prompts[action] || statuses[order.status]}</p><ErrorBox message={error}/>
        {(purchase||returning)&&<>
          <Field label={purchase?'Позиція закупівлі':'Позиція відвантаження'}><select required value={choice} onChange={e=>{setChoice(e.target.value);setUnits('1')}}>
            {entries.map(x=><option key={x.id} value={x.id}>{x.label} · залишилось {num(x.left)}</option>)}
          </select></Field>
          <Field label="Кількість"><input type="number" required min="1" max={entry?.left||1} value={units} onChange={e=>setUnits(e.target.value)}/></Field>
        </>}
        {delivery&&<DataState resource={refs}>{d=>returning ?
          <Field label="Комірка повернення"><select value={place} onChange={e=>setPlace(e.target.value)}>
            <option value="original">Початкова комірка</option><option value="">Без комірки</option>
            {d.items.map(x=><option key={x.id} value={x.id}>{x.address}</option>)}
          </select></Field> : <LocationSelect items={d.items} value={place} onChange={setPlace}/>}</DataState>}
        {purchase&&<>
          <Field label="Номер партії" hint="Можна залишити порожнім."><input value={lot} maxLength={64} onChange={e=>setLot(e.target.value)} placeholder="LOT-001"/></Field>
          <Field label="Серійні номери" hint="Необов’язково. Один номер на одиницю товару, кожен із нового рядка."><textarea value={serials} maxLength={6600} onChange={e=>setSerials(e.target.value)}/></Field>
        </>}
        <Field label="Примітка" hint={purchase?'Наприклад, номер накладної або причина недопоставки.':undefined}><textarea maxLength={500} value={note} onChange={e=>setNote(e.target.value)}/></Field>
      </div>
      <div className="modal-footer"><button className="btn" type="button" onClick={onClose}>Закрити</button><button className={'btn '+(action==='cancel'?'danger':'primary')} disabled={busy||(delivery&&!refs.data)}><Check size={16}/>Підтвердити</button></div>
    </form>
  </Modal>
}

function OrderDetails({id,revision,user,warehouses,onSaved}) {
  const resource=useData(()=>api('/orders/'+id),[id,revision])
  const [action,setAction]=useState('')
  return <><button className="back-link" onClick={()=>shown()}><ArrowLeft size={16}/>До замовлень</button>
    <DataState resource={resource}>{d=>{
      const canWork=user.role!=='manager'
      const options=(sequence[d.kind]?.[d.status]||[]).filter(a=>canWork && warehouses.some(w=>w.id===(a==='receive'&&d.kind==='transfer'?d.destination_id:d.warehouse_id)))
      const destination=d.destination?' → '+d.destination:''
      const resultLabel=d.kind==='purchase'?'Прийнято':d.kind==='sale'?'Відвантажено':'Відправлено'
      const partner=d.supplier||d.customer||d.destination||''
      return <>
        <Heading eyebrow={kinds[d.kind]} title={d.number} description={d.warehouse+destination+' · '+date(d.created_at)} action={<Status status={d.status}/>}/>
        <section className="panel phase-summary">
          <div><strong>{partner||d.warehouse}</strong><p className="muted">{d.note||'Створив: '+d.author}</p></div>
          {!!options.length&&<div className="phase-actions">{options.map((key,index)=><button key={key} className={'btn '+(!index?'primary':'')} onClick={()=>setAction(key)}>{commands[key]}</button>)}</div>}
          {d.status==='transit'&&<p className="muted">Товар буде додано на склад призначення після приймання.</p>}
        </section>
        <section className="panel phase-section"><div className="panel-title"><div><h2>Позиції замовлення</h2><p>Запланована кількість, фактичний рух і дані для комплектування.</p></div><span className="count-pill">{d.items.length}</span></div>
          <div className="table-scroll"><table><thead><tr><th>Товар</th><th className="right">План</th><th className="right">{resultLabel}</th><th>Комірки та партії</th></tr></thead><tbody>
            {d.items.map(line=><tr key={line.id}>
              <td><a className="text-button" href={'#products/'+line.product_id}>{line.product}</a><small className="sku">{line.sku}</small></td>
              <td className="right nowrap">{num(line.quantity)} {line.unit}</td>
              <td className="right nowrap">{num(line.processed)} {line.unit}</td>
              <td>{line.allocations.length?<ul className="phase-allocation">{line.allocations.map(a=><li key={a.id}>{bucketLabel(a)} · <strong>{num(a.quantity)}</strong>
                {!!a.returned&&<small> · повернено {num(a.returned)}</small>}</li>)}</ul>:'—'}</td>
            </tr>)}
          </tbody></table></div>
        </section>
        <section className="panel phase-section"><div className="panel-title"><div><h2>Історія замовлення</h2><p>Хто виконав дію, коли та з яким товаром.</p></div></div>
          <ol className="phase-timeline">{[...d.events].reverse().map(event=><li key={event.id}>
            <div><strong>{inventoryActions[event.action]||event.action}</strong><span className="muted">{date(event.created_at)} · {event.author}</span></div>
            {event.note&&<p>{event.note}</p>}
            {event.changes.length>0&&<ul className="phase-allocation">{event.changes.map(change=>{
              const line=d.items.find(x=>x.product_id===change.product_id)
              const warehouse=change.warehouse_id===d.warehouse_id?d.warehouse:d.destination
              return <li key={change.id}>{line?.sku} · {warehouse} · {bucketLabel(change)} · <strong>{change.delta>0?'+':''}{num(change.delta)}</strong></li>
            })}</ul>}
          </li>)}</ol>
        </section>
        {action&&<OrderAction order={d} action={action} onClose={()=>setAction('')} onSaved={onSaved}/>}
      </>
    }}</DataState>
  </>
}

export function Orders(props) {
  return props.id ? <OrderDetails {...props}/> : <OrderList {...props}/>
}

function OrderList({user,warehouseId,warehouseName,revision,onSaved}) {
  const [kind,setKind]=useState(''), [status,setStatus]=useState(''), [number,setNumber]=useState('')
  const [page,setPage]=useState(1), [show,setShow]=useState(false)
  const resource=useData(()=>api('/orders'+query({warehouse_id:warehouseId,kind,status,number,page})),
    [warehouseId,kind,status,number,page,revision])
  const update=setter=>e=>{setter(e.target.value);setPage(1)}
  return <>
    <Heading eyebrow="ЗАМОВЛЕННЯ Й РУХ ТОВАРІВ" title="Замовлення" description={warehouseName+' · Закупівлі, клієнтські замовлення та переміщення'}
      action={user.role!=='manager'&&<button className="btn primary" onClick={()=>setShow(true)}><Plus size={17}/>Нове замовлення</button>}/>
    <section className="panel">
      <div className="filterbar phase-filter">
        <input aria-label="Номер замовлення" placeholder="Номер, наприклад КЗ-000001" value={number} onChange={update(setNumber)}/>
        <select aria-label="Вид замовлення" onChange={update(setKind)} value={kind}>
          <option value="">Усі види</option>{Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select>
        <select aria-label="Стан замовлення" onChange={update(setStatus)} value={status}>
          <option value="">Усі стани</option>{Object.entries(statuses).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </select>
      </div>
      <DataState resource={resource}>{d=>d.items.length ? <><div className="table-scroll"><table><thead>
        <tr><th>Номер і вид</th><th>Клієнт, постачальник або склад</th><th>Стан</th><th>Створено</th></tr></thead><tbody>
        {d.items.map(o=><tr key={o.id}>
          <td><a className="text-button" href={'#orders/'+o.id}>{o.number}</a><small className="sku">{kinds[o.kind]}</small></td>
          <td>{o.customer||o.supplier||o.warehouse+' → '+o.destination}</td><td><Status status={o.status}/></td><td className="nowrap">{date(o.created_at)}</td>
        </tr>)}
      </tbody></table></div><PageNav data={d} page={page} onChange={setPage}/></>:<Empty title="Замовлень немає"
        text="Створіть закупівлю чи клієнтське замовлення або змініть фільтри." action={<ClipboardCheck size={24}/>}/>}</DataState>
    </section>
    {show&&<OrderForm {...{warehouseId,warehouseName,revision,onSaved}} onClose={()=>setShow(false)}/>}
  </>
}
