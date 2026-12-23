"use client";
import {useEffect,useRef,useState, type ReactNode} from 'react';
import {Shirt, ChevronLeft, ChevronRight, CircleCheck, Info, ClipboardList, Expand, X} from 'lucide-react';
import {type Study,api,imageUrl} from './types';
import {options,type Option} from './questionnaire';
import {cityOptions,parsePrice,priceBands,lastPurchaseOptions,isLastPurchasePrice,noPurchase,COMMENT_LIMIT,MAX_SELECTION,SHORT_SURVEY_VERSION} from './short-survey';

type SurveyPrint = {id:string;title:string;description:string};
type Step = 'intro'|'profile'|'last-purchase'|'gallery'|'price'|'comment'|'done';
type Draft = {
 id:string; step:Step; gender:string; age:string; city:string; selected:string[];
 none:boolean; price:string; amount:string; comment:string; lastPurchasePrice:string; previewSelection?:SurveyPrint[];
};
const newDraft = ():Draft => ({
 id:crypto.randomUUID(),step:'intro',gender:'',age:'',city:'',selected:[],
 none:false,price:'',amount:'',comment:'',lastPurchasePrice:'',
});
const priceOptions:readonly Option[] = [
 ...priceBands.map(({id,label})=>[id,label] as const),
 ['custom','Указать свою сумму'],['none',noPurchase],
];

function Question({title,children}:{title:string;children:ReactNode}) {
 return <fieldset className="question short-question"><legend>{title}</legend>{children}</fieldset>;
}
function Choices({items,value,change}:{items:readonly Option[];value:string;change:(v:string)=>void}) {
 return <div className="choice-grid">{items.map(([id,label])=>
  <button type="button" className={'choice '+(value===id?'chosen':'')} aria-pressed={value===id} key={id} onClick={()=>change(id)}>
   <span className="radio-dot"/>{label}
  </button>
 )}</div>;
}

function FullImage({print,attempt,trigger,onClose}:{print:SurveyPrint;attempt?:string;trigger:HTMLButtonElement;onClose:()=>void}) {
 const dialog=useRef<HTMLDialogElement>(null);
 useEffect(()=>{
  const element=dialog.current!;
  const scroll=window.scrollY;
  const overflow=document.body.style.overflow;
  document.body.style.overflow='hidden';
  element.showModal();
  return ()=>{
   element.close();
   document.body.style.overflow=overflow;
   trigger.focus({preventScroll:true});
   window.scrollTo(0,scroll);
  };
 },[trigger]);
 return <dialog ref={dialog} className="short-lightbox" aria-label={print.title} onCancel={event=>{event.preventDefault();onClose()}}>
  <header><span>{print.title}</span><button type="button" className="btn secondary" onClick={onClose} aria-label="Закрыть просмотр" autoFocus><X size={24}/></button></header>
  <img src={imageUrl(print.id,attempt)} alt={print.title}/>
 </dialog>;
}

export default function Survey() {
 const [study,setStudy]=useState<Pick<Study,'id'|'title'|'description'>|null>(null);
 const [draft,setDraft]=useState<Draft|null>(null);
 const [prints,setPrints]=useState<SurveyPrint[]>([]);
 const [preview,setPreview]=useState(false);
 const [loading,setLoading]=useState(true);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState('');
 const [expanded,setExpanded]=useState<{print:SurveyPrint;trigger:HTMLButtonElement}|null>(null);
 const previewPrints=useRef<SurveyPrint[]>([]);
 const storageKey=useRef('');

 useEffect(()=>{
  let active=true;
  const query=new URLSearchParams(location.search);
  const studyId=query.get('id')||'';
  const requestedPreview=query.get('preview')==='1';
  async function load() {
   const data=await api('survey',undefined,studyId,requestedPreview);
   if(!active)return;
   const suffix=studyId+(data.preview?'-preview':'');
   storageKey.current='printlab-draft-v5-'+suffix;
   let restored=newDraft();
   try {
    const saved=sessionStorage.getItem(storageKey.current);
    const old=saved?null:sessionStorage.getItem('printlab-draft-v4-'+suffix);
    if(saved||old){
     const candidate=JSON.parse((saved||old)!);
     if(candidate && typeof candidate.id==='string' && Array.isArray(candidate.selected) && ['intro','profile','last-purchase','gallery','price','comment','done'].includes(candidate.step)){
      restored={...restored,...candidate};
      if(old&&['gallery','price','comment'].includes(restored.step)){
       restored.step='last-purchase';
       if(data.preview)restored={...restored,selected:[],none:false,price:'',amount:''};
      }
      if(['gallery','price','comment'].includes(restored.step)&&!isLastPurchasePrice(restored.lastPurchasePrice))restored.step='last-purchase';
     }
    }
    if(!data.preview&&(localStorage.getItem('printlab-submitted-v4-'+studyId)||localStorage.getItem('printlab-submitted-v5-'+studyId)))restored.step='done';
   } catch {}
   let selection:SurveyPrint[]=[];
   if(data.preview&&Array.isArray(restored.previewSelection)){
    selection=restored.previewSelection;previewPrints.current=selection;
   } else if(['gallery','price','comment'].includes(restored.step)) {
    if(data.preview)restored={...restored,step:'last-purchase',selected:[],none:false};
    else selection=(await api('selection',{study:studyId,id:restored.id})).prints;
   }
   if(!active)return;
   setPrints(selection);
   setStudy(data.study);
   setPreview(data.preview);
   setDraft(restored);
  }
  load().catch(e=>{if(active)setError(e.message)}).finally(()=>{if(active)setLoading(false)});
  return ()=>{active=false};
 },[]);
 useEffect(()=>{
  if(!draft||!storageKey.current)return;
  try {sessionStorage.setItem(storageKey.current,JSON.stringify(draft))} catch {}
 },[draft]);

 function update(patch:Partial<Draft>) {
  setError('');
  setDraft(previous=>previous&&({...previous,...patch}));
 }
 function go(step:Step) {
  update({step});
  window.scrollTo(0,0);
 }
 function toggle(id:string) {
  if(!draft)return;
  const selected=draft.selected;
  if(selected.includes(id))update({selected:selected.filter(value=>value!==id)});
  else if(selected.length===MAX_SELECTION)setError('Можно выбрать не более 5 принтов.');
  else update({selected:[...selected,id],none:false});
 }
 function currentPrice(d:Draft) {
  if(d.price==='none')return parsePrice({kind:'none'});
  if(d.price==='custom')return parsePrice({kind:'custom',amount:/^\d+$/.test(d.amount)?Number(d.amount):NaN});
  return parsePrice({kind:'band',band:d.price});
 }
 async function next() {
  if(!draft||!study||busy)return;
  const {step,gender,age,city,selected,none,comment,id}=draft;
  if(step==='intro'){go('profile');return}
  if(step==='gallery'){
   if(!none&&!selected.length){setError('Выберите принты или отметьте «Ни один принт не подходит».');return}
   go(none?'comment':'price');
   return;
  }
  if(step==='price'){
   if(!currentPrice(draft)){setError('Выберите диапазон или укажите положительную сумму в целых рублях.');return}
   go('comment');
   return;
  }
  if(step==='profile'){if(!gender||!age||!city){setError('Выберите пол, возраст и населённый пункт.');return}go('last-purchase');return}
  if(!isLastPurchasePrice(draft.lastPurchasePrice)){setError('Выберите стоимость последней футболки.');return}
  setBusy(true);
  setError('');
  try {
   if(step==='last-purchase'){
    if(preview&&previewPrints.current.length)setPrints(previewPrints.current);
    else {
     const data=await api('selection',{study:study.id,id,preview});
     setPrints(data.prints);
     if(preview){previewPrints.current=data.prints;update({previewSelection:data.prints});}
    }
    go('gallery');
   } else if(step==='comment'){
    if(!preview){
     await api('submit',{study:study.id,id,gender,answer:{
      version:SHORT_SURVEY_VERSION,age,city,selected,none,lastPurchasePrice:draft.lastPurchasePrice,price:none?null:currentPrice(draft),comment,
     }});
     try {localStorage.setItem('printlab-submitted-v5-'+study.id,'1')} catch {}
    }
    go('done');
   }
  } catch(e) {setError((e as Error).message)} finally {setBusy(false)}
 }
 function back() {
  if(!draft)return;
  const previous={profile:'intro','last-purchase':'profile',gallery:'last-purchase',price:'gallery',comment:draft.none?'gallery':'price'} as const;
  if(draft.step in previous)go(previous[draft.step as keyof typeof previous]);
 }
 function restart() {
  previewPrints.current=[];
  setPrints([]);
  setDraft(newDraft());
  setError('');
  window.scrollTo(0,0);
 }

 const step=draft?.step;
 const attempt=preview?undefined:draft?.id;
 return <div className="survey-shell">
  <header className="survey-header">
   <div className="brand"><div className="brand-icon"><Shirt size={25}/></div><div><strong>Принт<span>Лаб</span></strong><small>Исследование спроса</small></div></div>
   {preview&&<span className="tag neutral">Предпросмотр</span>}
  </header>
  <main className="survey-main short-survey">
   {loading?<div className="survey-card center"><ClipboardList size={30}/><h1>Загружаем анкету…</h1></div>
   :!study||!draft?<div className="survey-card center"><Info size={30}/><h1>Опрос недоступен</h1><p role="alert">{error}</p></div>
   :step==='intro'?<div className="survey-card survey-intro">
    <div className="intro-icon"><Shirt size={42}/></div><h1>{study.title}</h1><p>{study.description}</p>
    <button className="btn primary wide" onClick={next}>Начать опрос <ChevronRight size={18}/></button>
   </div>
   :step==='done'?<div className="survey-card center">
    <div className="success-icon"><CircleCheck size={52}/></div><h1>{preview?'Предпросмотр завершён':'Спасибо за ваше мнение!'}</h1>
    <p>{preview?'Ответы не были сохранены.':'Ваши ответы успешно учтены.'}</p>
    {preview&&<button className="btn primary" onClick={restart}>Пройти ещё раз</button>}
   </div>
   :<div className="survey-card survey-design">
    {step==='profile'&&<>
     <h1>О вас</h1>
     <Question title="Пол"><Choices items={options.gender} value={draft.gender} change={gender=>update({gender})}/></Question>
     <Question title="Возраст"><Choices items={options.age} value={draft.age} change={age=>update({age})}/></Question>
     <Question title="Где вы живёте?"><Choices items={cityOptions} value={draft.city} change={city=>update({city})}/></Question>
    </>}
    {step==='last-purchase'&&<>
     <h1>За сколько вы купили свою последнюю футболку?</h1>
     <p>Учитывайте любую футболку, не обязательно с принтом.</p>
     <Question title="Цена последней покупки"><Choices items={lastPurchaseOptions} value={draft.lastPurchasePrice} change={lastPurchasePrice=>update({lastPurchasePrice})}/></Question>
    </>}
    {step==='gallery'&&<>
     <h1>Какие принты вы бы выбрали?</h1>
     <p className="muted">Отметьте до пяти вариантов галочками на фотографиях. Нажмите на изображение, чтобы увеличить.</p>
     <p className="short-count" aria-live="polite">Выбрано {draft.selected.length} из {MAX_SELECTION}</p>
     <div className="short-gallery">{prints.map(print=>{
      const chosen=draft.selected.includes(print.id);
      return <article className={'short-print '+(chosen?'chosen':'')} key={print.id}>
       <button className="short-print-image" type="button" aria-label={'Увеличить: '+print.title} onClick={event=>setExpanded({print,trigger:event.currentTarget})}>
        <img src={imageUrl(print.id,attempt)+'&thumbnail=1'} alt={print.title} loading="lazy" decoding="async"/>
        <Expand size={18} aria-hidden="true"/>
       </button>
       <label className="short-check" title={chosen?'Снять выбор':'Выбрать принт'}>
        <input type="checkbox" aria-label={'Выбрать: '+print.title} checked={chosen} onChange={()=>toggle(print.id)}/>
       </label>
       <div className="short-print-title">{print.title}</div>
      </article>
     })}</div>
     <div className="short-none"><Choices items={[['none','Ни один принт не подходит']]} value={draft.none?'none':''}
      change={()=>update({none:!draft.none,selected:[],price:'',amount:''})}/></div>
     {expanded&&<FullImage print={expanded.print} trigger={expanded.trigger} attempt={attempt} onClose={()=>setExpanded(null)}/>}
    </>}
    {step==='price'&&<>
     <h1>Сколько вы готовы заплатить?</h1>
     <p>Выберите максимальную сумму за футболку с одним из выбранных принтов.</p>
     <Question title="Цена футболки"><Choices items={priceOptions} value={draft.price}
      change={price=>update({price,amount:price==='custom'?draft.amount:''})}/></Question>
     {draft.price==='custom'&&<label className="short-input">Ваша сумма, ₽
      <input type="text" inputMode="numeric" value={draft.amount} onChange={e=>update({amount:e.target.value})}/>
     </label>}
    </>}
    {step==='comment'&&<>
     <h1>Хотите что-то добавить?</h1>
     <label className="short-input">Комментарий (необязательно)
      <textarea rows={4} maxLength={COMMENT_LIMIT} value={draft.comment} onChange={e=>update({comment:e.target.value})}/>
     </label>
    </>}
    {error&&<div className="error" role="alert">{error}</div>}
    <div className="survey-actions">
     <button className="btn secondary" disabled={busy} onClick={back}><ChevronLeft size={18}/> Назад</button>
     <button className="btn primary" disabled={busy} onClick={next}>
      {busy?'Подождите…':step==='comment'?(preview?'Завершить предпросмотр':'Отправить ответы'):'Продолжить'}<ChevronRight size={18}/>
     </button>
    </div>
   </div>}
  </main>
  <footer className="survey-footer">ПринтЛаб · Исследование спроса</footer>
 </div>;
}
