import React, {useState} from 'react'
import {ArrowRightLeft, Check, ImagePlus, MapPin, Package, Plus, Star, Trash2} from 'lucide-react'
import {api, query} from './api'
import {bucketLabel, inventoryActions, LocationSelect} from './orders'
import {DataState, Empty, ErrorBox, Field, Heading, Modal, PageNav, date, num, useData} from './ui'

export function CatalogPhoto({product, large=false}) {
  const size=large?82:40
  return product.primary_photo
    ? <img className={'catalog-photo'+(large?' catalog-photo-large':'')} src={product.primary_photo.thumbnail}
        alt={large?'Фото товару: '+product.name:''} width={size} height={size} loading={large?'eager':'lazy'}/>
    : <span className={'product-icon'+(large?' big':'')}><Package size={large?35:20}/></span>
}

export function Gallery({product,user,revision,onSaved}) {
  const url='/products/'+product.id+'/photos'
  const photos=useData(()=>api(url),[product.id,revision])
  const [selected,setSelected]=useState(null), [file,setFile]=useState(null), [label,setLabel]=useState('')
  const [error,setError]=useState(''), [busy,setBusy]=useState(false), [remove,setRemove]=useState(null)
  const editable=user.role==='admin'&&!product.archived
  async function call(path, options, message) {
    setBusy(true);setError('')
    try {
      const data=await api(url+path,options)
      onSaved(message)
      return data
    } catch(e){setError(e.message);return null}finally{setBusy(false)}
  }
  async function upload(event) {
    event.preventDefault()
    if(!file)return
    const form=event.currentTarget
    const payload=new FormData()
    payload.append('photo',file);payload.append('label',label)
    const data=await call('',{method:'POST',form:payload},'Фото додано.')
    if(data){setFile(null);setLabel('');form.reset();setSelected(data.id)}
  }
  return <section className="panel phase-section">
    <div className="panel-title"><div><h2>Фотографії товару</h2><p>Головне фото показано в каталозі. Решта доступні в галереї.</p></div></div>
    <div className="phase-gallery">
      <DataState resource={photos}>{({items})=>{
        const active=items.find(p=>p.id===selected)||items[0]
        return active ? <div className="phase-gallery-layout">
          <div className="phase-photo-stage"><img src={active.url} alt={active.label}/></div>
          <div className="phase-photo-aside">
            <p><strong>{active.label}</strong>{active.primary&&<span className="badge green"><Star size={12}/>Головне фото</span>}</p>
            <div className="phase-thumbnails" aria-label="Галерея товару">{items.map((photo,index)=><button type="button" key={photo.id}
              className={'phase-thumb '+(active.id===photo.id?'selected':'')} aria-pressed={active.id===photo.id}
              aria-label={'Переглянути фото '+(index+1)} title={photo.label} onClick={()=>setSelected(photo.id)}>
              <img src={photo.thumbnail} alt=""/>{photo.primary&&<Star size={12}/>}
            </button>)}</div>
            {editable&&<div className="phase-actions">
              {!active.primary&&<button className="btn" disabled={busy} onClick={()=>call('/'+active.id+'/primary',{method:'PUT'},'Головне фото оновлено.')}><Star size={15}/>Зробити головним</button>}
              <button className="btn" disabled={busy} onClick={()=>{setRemove(active);setError('')}}><Trash2 size={15}/>Видалити фото</button>
            </div>}
          </div>
        </div>:<div className="phase-no-photo"><Package size={27}/><p>Фото ще не додано.</p></div>
      }}</DataState>
      {!remove&&<ErrorBox message={error}/>}
      {editable&&<details className="phase-upload" open={file?true:undefined}>
        <summary><ImagePlus size={16}/>Додати фото</summary>
        <form onSubmit={upload}>
          <div className="form-grid"><Field label="Файл із фото" hint="JPG, PNG або WebP · до 5 МБ · максимум 8 фото на товар.">
            <input type="file" accept="image/jpeg,image/png,image/webp" required onChange={e=>setFile(e.target.files[0]||null)}/>
          </Field>
          <Field label="Підпис до фото"><input value={label} onChange={e=>setLabel(e.target.value)} maxLength={120} placeholder="Наприклад: вигляд спереду"/></Field></div>
          <button className="btn primary" disabled={busy||!file}><ImagePlus size={16}/>Завантажити фото</button>
        </form>
      </details>}
    </div>
    {remove&&<Modal title="Видалити фото?" onClose={()=>{setRemove(null);setError('')}}>
      <div className="form-body"><p>{remove.label}</p><p className="muted">Якщо видалити головне фото, наступне фото стане головним.</p><ErrorBox message={error}/></div>
      <div className="modal-footer"><button className="btn" onClick={()=>{setRemove(null);setError('')}}>Закрити</button>
        <button className="btn danger" disabled={busy} onClick={async()=>{if(await call('/'+remove.id,{method:'DELETE'},'Фото видалено.')){setRemove(null);setSelected(null)}}}>Видалити</button></div>
    </Modal>}
  </section>
}

function BinAction({product,warehouseId,items,stockRevision,initial,action,onClose,onSaved}) {
  const writingOff=action==='writeoff'
  const [row,setRow]=useState(String(initial.id??'default')), [target,setTarget]=useState('')
  const [units,setUnits]=useState('1'), [note,setNote]=useState('')
  const [error,setError]=useState(''), [busy,setBusy]=useState(false)
  const loc=useData(()=>writingOff?Promise.resolve({items:[]}):api('/locations'+query({warehouse_id:warehouseId})),[warehouseId,writingOff])
  const source=items.find(b=>String(b.id??'default')===row)
  async function submit(event) {
    event.preventDefault();setError('');setBusy(true)
    try {
      await api('/inventory/'+product.id+'/'+action+query({warehouse_id:warehouseId}),{
        method:'POST',body:{revision:stockRevision,bucket_id:source.id,location_id:target||null,quantity:units,note},
      })
      onSaved(writingOff?'Списання збережено.':'Товар перекладено в іншу комірку.');onClose()
    } catch(e){setError(e.message)}finally{setBusy(false)}
  }
  return <Modal title={writingOff?'Списати з цієї комірки':'Перекласти в іншу комірку'} onClose={onClose}>
    <form onSubmit={submit}><div className="form-body"><ErrorBox message={error}/>
      <Field label="Звідки"><select value={row} onChange={e=>{setRow(e.target.value);setUnits('1');setTarget('')}}>
        {items.filter(b=>b.available).map(b=><option key={b.id??'default'} value={b.id??'default'}>{bucketLabel(b)} · вільно {num(b.available)}</option>)}
      </select></Field>
      {!writingOff&&<DataState resource={loc}>{d=><LocationSelect items={d.items.filter(x=>x.id!==source?.location_id)}
        label="Куди" value={target} onChange={setTarget} fallback={source?.location_id==null?'Виберіть комірку':'Без комірки'}/>}</DataState>}
      <Field label="Кількість"><input type="number" min="1" max={source?.available||1} value={units} required onChange={e=>setUnits(e.target.value)}/></Field>
      <Field label={writingOff?"Причина списання":"Примітка"}><textarea required={writingOff} maxLength={500} value={note} onChange={e=>setNote(e.target.value)}/></Field>
    </div><div className="modal-footer"><button type="button" className="btn" onClick={onClose}>Закрити</button>
      <button className={'btn '+(writingOff?'danger':'primary')} disabled={busy||!source||(!writingOff&&(!loc.data||(!target&&source.location_id==null)))}><Check size={16}/>{writingOff?'Списати':'Перекласти'}</button>
    </div></form>
  </Modal>
}

export function Inventory({product,warehouseId,warehouses,revision,user,onSaved}) {
  const url='/inventory/'+product.id
  const stock=useData(()=>api(url+query({warehouse_id:warehouseId})),[product.id,warehouseId,revision])
  const [filter,setFilter]=useState({lot:'',serial:'',all:false}), [draft,setDraft]=useState({lot:'',serial:''})
  const [page,setPage]=useState(1), [moving,setMoving]=useState(null)
  const events=useData(()=>api(url+'/history'+query({warehouse_id:filter.all?null:warehouseId,
    lot:filter.lot,serial:filter.serial,page,per_page:10})),[warehouseId,revision,filter,page])
  return <>
    <section className="panel phase-section">
      <div className="panel-title"><div><h2>Комірки, партії та серійні номери</h2><p>Фізична кількість, резерви й доступний товар.</p></div></div>
      <DataState resource={stock}>{({items,revision:stockRevision})=>items.length?<div className="table-scroll"><table>
        <thead><tr><th>Комірка</th><th>Партія</th><th>Серійний номер</th><th className="right">Фактично</th>
          <th className="right">В резерві</th><th className="right">Вільно</th>{user.role!=='manager'&&<th aria-label="Дії"/>}</tr></thead>
        <tbody>{items.map(x=><tr key={x.id??'default'}>
          <td>{x.location}</td><td>{x.lot||'—'}</td><td>{x.serial||'—'}</td><td className="right">{num(x.quantity)}</td>
          <td className="right">{num(x.reserved)}</td><td className="right">{num(x.available)}</td>
          {user.role!=='manager'&&<td><div className="row-actions"><button className="icon-button" title="Перекласти" aria-label={'Перекласти: '+bucketLabel(x)} disabled={!x.available}
            onClick={()=>setMoving({source:x,action:'relocate'})}><ArrowRightLeft size={17}/></button>
            <button className="icon-button" title="Списати" aria-label={'Списати: '+bucketLabel(x)} disabled={!x.available}
            onClick={()=>setMoving({source:x,action:'writeoff'})}><Trash2 size={16}/></button></div></td>}
        </tr>)}</tbody>
      </table>{moving&&<BinAction {...{product,warehouseId,items,stockRevision,onSaved}} initial={moving.source} action={moving.action} onClose={()=>setMoving(null)}/>}</div>
        :<Empty title="На складі немає цього товару" text="Після приймання тут з’являться партії та комірки."/>}</DataState>
    </section>
    <section className="panel phase-section">
      <div className="panel-title"><div><h2>Історія партій</h2><p>Приймання, відвантаження, повернення та зміни комірок.</p></div></div>
      <form className="phase-trace-controls" onSubmit={e=>{e.preventDefault();setFilter({...filter,...draft});setPage(1)}}>
        <Field label="Фільтр за партією"><input value={draft.lot} maxLength={64} onChange={e=>setDraft({...draft,lot:e.target.value})}/></Field>
        <Field label="Фільтр за серійним номером"><input value={draft.serial} maxLength={64} onChange={e=>setDraft({...draft,serial:e.target.value})}/></Field>
        <button className="btn" type="submit">Знайти в історії</button>
        <label className="checkbox"><input type="checkbox" checked={filter.all} onChange={e=>{setFilter({...filter,all:e.target.checked});setPage(1)}}/>Усі доступні склади</label>
      </form>
      <DataState resource={events}>{d=>d.items.length?<><div className="table-scroll"><table><thead><tr>
        <th>Дія та дата</th><th>Склад і комірка</th><th>Партія / серія</th><th className="right">Зміна</th><th>Замовлення</th>
      </tr></thead><tbody>{d.items.map(x=><tr key={x.id}>
        <td><strong>{inventoryActions[x.action]}</strong><small className="sku">{date(x.created_at)} · {x.author}</small></td>
        <td>{warehouses.find(w=>w.id===x.warehouse_id)?.name||'Склад'}<small className="sku">{x.location}</small></td>
        <td>{x.lot||'—'}{x.serial&&<small className="sku">{x.serial}</small>}</td><td className="right">{x.delta>0?'+':''}{num(x.delta)}</td>
        <td>{x.order_id?<a className="text-button" href={'#orders/'+x.order_id}>Переглянути #{x.order_id}</a>:x.note||'—'}</td>
      </tr>)}</tbody></table></div><PageNav data={d} page={page} onChange={setPage}/></>:<Empty title="Немає записів про партії"
        text="Тут відображаються операції із замовлень і перекладання між комірками. Старі операції є в історії товару нижче."/>}</DataState>
    </section>
  </>
}

function NewLocation({warehouseId,onClose,onSaved}) {
  const [form,setForm]=useState({zone:'',code:'',name:''}), [error,setError]=useState(''), [busy,setBusy]=useState(false)
  async function submit(e) {
    e.preventDefault();setBusy(true);setError('')
    try {
      await api('/locations'+query({warehouse_id:warehouseId}),{method:'POST',body:form})
      onSaved('Комірку створено.');onClose()
    } catch(e){setError(e.message)}finally{setBusy(false)}
  }
  return <Modal title="Додати комірку" onClose={onClose}><form onSubmit={submit}>
    <div className="form-body"><ErrorBox message={error}/>
      {[['zone','Код зони','A',30],['code','Код комірки','A-01',30],['name','Опис','Стелаж 1, полиця 2',100]].map(([key,label,placeholder,maxLength])=>
        <Field label={label} key={key}><input required={key!=='name'} {...{placeholder,maxLength}} value={form[key]}
          onChange={e=>setForm({...form,[key]:e.target.value})}/></Field>)}</div>
    <div className="modal-footer"><button className="btn" type="button" onClick={onClose}>Закрити</button><button className="btn primary" disabled={busy}><Check size={16}/>Зберегти комірку</button></div>
  </form></Modal>
}

export function Locations({warehouseId,warehouseName,revision,user,onSaved}) {
  const data=useData(()=>api('/locations'+query({warehouse_id:warehouseId})),[warehouseId,revision])
  const [show,setShow]=useState(false)
  return <>
    <Heading eyebrow="АДРЕСНЕ ЗБЕРІГАННЯ" title="Комірки" description={warehouseName+' · Зони та місця зберігання'}
      action={user.role==='admin'&&<button className="btn primary" onClick={()=>setShow(true)}><Plus size={17}/>Додати комірку</button>}/>
    <section className="panel">
      <DataState resource={data}>{d=>d.items.length?<div className="table-scroll"><table><thead><tr><th>Зона</th><th>Комірка</th><th>Опис</th></tr></thead>
        <tbody>{d.items.map(x=><tr key={x.id}><td><span className="category-label">{x.zone}</span></td><td><strong>{x.code}</strong></td><td>{x.name||'—'}</td></tr>)}</tbody></table></div>
        :<Empty title="Комірок ще немає" text="Адміністратор може додати зону та код комірки для приймання товарів." action={<MapPin size={23}/>}/>}</DataState>
    </section>
    {show&&<NewLocation {...{warehouseId,onSaved}} onClose={()=>setShow(false)}/>}
  </>
}
