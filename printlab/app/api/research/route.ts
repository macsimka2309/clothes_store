import { SHORT_SURVEY_VERSION, parseShortAnswer, readStoredShortAnswer } from '../../short-survey';
import { attemptStudy, shownPrints, selectPrints, recordImpressions } from '../../../server/survey';
import { database, getStudy, lists, STUDY_ID, transaction, hasPrintResponses } from '../../../server/database';
import { isAdmin, isLocalAdmin, isSameOrigin } from '../../../server/auth';
export const runtime='nodejs';
export const dynamic='force-dynamic';
const json=(data:unknown,status=200)=>Response.json(data,{status,headers:{'Cache-Control':'no-store'}});
const error=(message:string,status=400)=>json({error:message},status);
const now=()=>new Date().toISOString();
const validId=(x:unknown):x is string=>typeof x==='string'&&/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(x);
const clean=(x:unknown,max:number)=>typeof x==='string'?x.trim().slice(0,max):'';
const summary=(s:NonNullable<ReturnType<typeof getStudy>>)=>({id:s.id,title:s.title,description:s.description,status:!!s.status,teePrices:JSON.parse(s.tee_prices),hoodiePrices:JSON.parse(s.hoodie_prices),created:s.created,printLimit:s.print_limit});
const isRange=(x:unknown):x is number[]=>Array.isArray(x)&&x.length>=2&&x.length<=10&&x.every(n=>Number.isInteger(n)&&n>=100&&n<=100000)&&new Set(x).size===x.length;
async function readImage(file:FormDataEntryValue|null){
 if(!(file instanceof File)||!['image/jpeg','image/png','image/webp'].includes(file.type)||file.size>8*1024*1024||file.size<10)return null;
 const bytes=new Uint8Array(await file.arrayBuffer());
 const mime=bytes[0]===255&&bytes[1]===216&&bytes[2]===255?'image/jpeg':bytes[0]===137&&bytes[1]===80&&bytes[2]===78&&bytes[3]===71&&bytes[4]===13&&bytes[5]===10&&bytes[6]===26&&bytes[7]===10?'image/png':String.fromCharCode(...bytes.slice(0,4))==='RIFF'&&String.fromCharCode(...bytes.slice(8,12))==='WEBP'?'image/webp':'';
 return mime===file.type?{mime,bytes}:null;
}
type StoredPrint={id:string;title:string;description:string;active:number;retired:number;mime:string;image:Uint8Array};
function editablePrint(id:string){return database().prepare('SELECT id,title,description,active,retired,mime,image FROM prints WHERE id=? AND study=? AND retired=0').get(id,STUDY_ID) as StoredPrint|undefined}
function removeVersion(p:StoredPrint){const d=database(),preserved=hasPrintResponses(STUDY_ID,p.id);if(preserved)d.prepare('UPDATE prints SET active=0,retired=1 WHERE id=? AND study=?').run(p.id,STUDY_ID);else d.prepare('DELETE FROM prints WHERE id=? AND study=?').run(p.id,STUDY_ID);return preserved}
const isPrintLimit=(value:unknown):value is number|null =>
 value===null || (typeof value==='number' && Number.isSafeInteger(value) && value>0);
const missingSurvey=()=>error('Опрос пока недоступен: нет активных принтов',409);

export async function GET(r:Request){try{
 const u=new URL(r.url),action=u.searchParams.get('action')||'workspace',id=u.searchParams.get('id')||'';
 if(action==='survey'){
  if(!validId(id))return error('Опрос не найден',404);
  const s=getStudy(id);if(!s)return error('Опрос не найден',404);
  const preview=u.searchParams.get('preview')==='1'&&isAdmin(r);
  if(!s.status&&!preview)return error('Сбор ответов ещё не открыт или завершён',403);
  if(!preview&&!lists(s.id).some(print=>print.active&&!print.retired))return missingSurvey();
  return json({study:{id:s.id,title:s.title,description:s.description},preview,questionnaireVersion:SHORT_SURVEY_VERSION});
 }
 if(action==='image'){
  if(!validId(id))return error('Изображение не найдено',404);
  const p=database().prepare('SELECT p.mime,p.image,p.active,p.retired,s.status FROM prints p JOIN studies s ON p.study=s.id WHERE p.id=?').get(id) as {mime:string;image:Uint8Array;active:number;retired:number;status:number}|undefined;
  const attempt=u.searchParams.get('attempt');
  const wasShown=p?.status&&validId(attempt)&&database().prepare(
   'SELECT 1 FROM survey_impressions WHERE attempt=? AND print=?'
  ).get(attempt,id);
  if(!p||(!(p.active&&!p.retired&&p.status)&&!wasShown&&!isAdmin(r)))return error('Изображение не найдено',404);
  const thumbnail=u.searchParams.get('thumbnail')==='1';
  if(thumbnail){
   try {
    const {default:sharp}=await import('sharp');
    const bytes=await sharp(p.image,{limitInputPixels:40_000_000}).autoOrient()
     .resize(480,480,{fit:'inside',withoutEnlargement:true}).webp({quality:82}).toBuffer();
    return new Response(new Uint8Array(bytes),{headers:{'Content-Type':'image/webp','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}});
   } catch {
    // Older uploads remain viewable even if a thumbnail cannot be generated.
   }
  }
  return new Response(new Uint8Array(p.image),{headers:{'Content-Type':p.mime,'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}});
 }
 if(action!=='workspace')return error('Неизвестный запрос',404);
 if(!isAdmin(r))return error('Войдите, чтобы открыть рабочее пространство',401);
 const s=getStudy()!;const rows=database().prepare('SELECT id,gender,payload,created FROM submissions WHERE study=? ORDER BY created DESC').all(s.id) as {id:string;gender:string;payload:string;created:string}[];
 return json({localMode:isLocalAdmin(r),study:summary(s),prints:lists(s.id),submissions:rows.map(x=>{const payload=JSON.parse(x.payload);const meta={id:x.id,gender:x.gender,created:x.created};
  const short=readStoredShortAnswer(payload);if(short)return {...meta,answers:[],short};
  return {...meta,answers:Array.isArray(payload)?payload:payload.answers??[],questionnaire:payload.questionnaire}})});
}catch(e){console.error('workspace read failed',e);return error('Не удалось загрузить данные. Попробуйте ещё раз.',500)}}

export async function POST(r:Request){try{
 const u=new URL(r.url),action=u.searchParams.get('action');
 if(!isSameOrigin(r))return error('Недопустимый источник запроса',403);
 const max=action==='add'||action==='edit'?9*1024*1024:256*1024;
 if(Number(r.headers.get('content-length')||0)>max)return error('Запрос слишком большой',413);
 if(action==='selection'){
  const b=await r.json();
  if(!validId(b?.study)||!validId(b?.id))return error('Некорректный идентификатор анкеты');
  const preview=b.preview===true;
  if(preview&&!isAdmin(r))return error('Предпросмотр доступен организатору',403);
  return transaction(()=>{
   const study=getStudy(b.study);
   if(!study)return error('Опрос не найден',404);
   if(!preview&&!study.status)return error('Сбор ответов закрыт',403);
   const assigned=preview?undefined:attemptStudy(b.id);
   if(assigned)return assigned===study.id?json({prints:shownPrints(b.id)}):error('Некорректный идентификатор анкеты',409);
   const prints=selectPrints(study.id,study.print_limit);
   if(!prints.length)return missingSurvey();
   if(!preview)recordImpressions(b.id,study.id,prints);
   return json({prints});
  });
 }
 if(action==='submit'){
  const b=await r.json();
  if(!validId(b?.study)||!validId(b?.id)||!['male','female','other','skip'].includes(b?.gender))return error('Проверьте ответы анкеты');
  return transaction(()=>{
   const d=database();
   const existing=d.prepare('SELECT study FROM submissions WHERE id=?').get(b.id);
   if(existing)return existing.study===b.study?json({ok:true,duplicate:true}):error('Некорректный идентификатор анкеты',409);
   const study=getStudy(b.study);
   if(!study||!study.status)return error('Сбор ответов закрыт',403);
   if(attemptStudy(b.id)!==study.id)return error('Подборка не найдена. Вернитесь к выбору принтов.',409);
   const answer=parseShortAnswer(b.answer,shownPrints(b.id).map(print=>print.id));
   if(!answer)return error('Проверьте ответы анкеты');
   d.prepare('INSERT INTO submissions (id,study,gender,payload,created) VALUES (?,?,?,?,?)').run(b.id,study.id,b.gender,JSON.stringify(answer),now());
   return json({ok:true});
  });
 }
 if(!isAdmin(r))return error('Требуется вход администратора',401);
 if(action==='add'||action==='edit'){
  const f=await r.formData(),title=clean(f.get('title'),100),desc=clean(f.get('description'),500),file=f.get('image'),id=f.get('id');
  const editing=action==='edit';
  if(!title||editing&&!validId(id))return error('Укажите название и корректный идентификатор принта');
  const image=file===null?null:await readImage(file);
  if((!editing||file!==null)&&!image)return error('Загрузите JPEG, PNG или WebP до 8 МБ с корректным форматом');
  return transaction(()=>{
   const d=database(),p=editing?editablePrint(String(id)):undefined;
   if(editing&&!p)return error('Принт не найден или уже изменён. Обновите коллекцию.',404);
   if(p?.active&&getStudy()!.status)return error('Сначала закройте сбор ответов, чтобы изменить активный принт',409);
   if(p&&!image&&p.title===title&&p.description===desc)return json({ok:true,id:p.id,preserved:false,unchanged:true});
   const replacement=crypto.randomUUID(),mime=image?.mime??p!.mime,bytes=image?.bytes??p!.image;
   d.prepare('INSERT INTO prints (id,study,title,description,mime,image,active,created) VALUES (?,?,?,?,?,?,?,?)').run(replacement,STUDY_ID,title,desc,mime,bytes,p?.active??1,now());
   const preserved=p?removeVersion(p):false;
   return json({ok:true,id:replacement,preserved});
  });
 }
 const b=await r.json();
 if(action==='delete'){
  if(!validId(b?.id))return error('Некорректный идентификатор принта');
  return transaction(()=>{const p=editablePrint(b.id);if(!p)return error('Принт не найден или уже удалён',404);
   if(p.active&&getStudy()!.status)return error('Сначала закройте сбор ответов, чтобы удалить активный принт',409);
   return json({ok:true,preserved:removeVersion(p)});
  });
 }
 if(action==='archive'){
  if(!validId(b?.id)||typeof b?.active!=='boolean')return error('Некорректный вариант');
  return transaction(()=>{const d=database(),p=d.prepare('SELECT active FROM prints WHERE id=? AND study=? AND retired=0').get(b.id,STUDY_ID);if(!p)return error('Принт не найден',404);if(!b.active&&p.active&&getStudy()!.status&&lists(STUDY_ID).filter(x=>x.active&&!x.retired).length===1)return error('Сначала закройте опрос: в активном исследовании должен остаться принт',409);d.prepare('UPDATE prints SET active=? WHERE id=? AND study=?').run(b.active?1:0,b.id,STUDY_ID);return json({ok:true});});
 }
 if(action==='settings'){
  const title=clean(b?.title,100),description=clean(b?.description,1000);
  if(!title||!description||typeof b?.status!=='boolean'||!isRange(b.teePrices)||!isRange(b.hoodiePrices)||(b.printLimit!==undefined&&!isPrintLimit(b.printLimit)))return error('Проверьте название, описание, размер подборки и исторические настройки цены');
  return transaction(()=>{if(b.status&&!lists(STUDY_ID).some(x=>x.active&&!x.retired))return error('Добавьте хотя бы один активный принт перед запуском');database().prepare('UPDATE studies SET title=?,description=?,status=?,tee_prices=?,hoodie_prices=?,print_limit=? WHERE id=?').run(title,description,b.status?1:0,JSON.stringify([...b.teePrices].sort((a,b)=>a-b)),JSON.stringify([...b.hoodiePrices].sort((a,b)=>a-b)),b.printLimit===undefined?getStudy()!.print_limit:b.printLimit,STUDY_ID);return json({ok:true});});
 }
 return error('Неизвестное действие',404);
}catch(e){console.error('research write failed',e);return error('Не удалось сохранить данные. Попробуйте ещё раз.',500)}}
