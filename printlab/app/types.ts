import type {ShortAnswer} from './short-survey';
import type {Questionnaire} from './questionnaire';
export type Study={id:string;title:string;description:string;status:boolean;teePrices:number[];hoodiePrices:number[];created:string;printLimit:number|null};
export type Print={id:string;title:string;description:string;active:number;created:string;retired?:number};
export const printLabel=(p:Print)=>p.title+(p.retired?' (история)':'');
export type Answer={id:string;rating:number;intent:number;product:string;tee:number;hoodie:number;comment:string};
export type Submission={id:string;gender:string;created:string;answers:Answer[];questionnaire?:Questionnaire;short?:ShortAnswer};
export type Workspace={localMode?:boolean;study:Study;prints:Print[];submissions:Submission[]};
export type Row=Answer&{gender:string;date:string;submission:string};
export const genders:Record<string,string>={male:"Мужчины",female:"Женщины",other:"Другой вариант",skip:"Не указано"};
export const productLabels:Record<string,string>={tee:"Футболка",hoodie:"Худи",both:"Оба варианта",none:"Ни один"};
export const money=(n:number|null)=>n===null?"—":Math.round(n).toLocaleString("ru-RU")+" ₽";
export const num=(n:number|null)=>n===null?"—":n.toLocaleString("ru-RU",{maximumFractionDigits:1});
export const percent=(n:number|null)=>n===null?"—":Math.round(n)+"%";
export function flatten(s:Submission[]):Row[]{return s.flatMap(x=>x.answers.map(a=>({...a,gender:x.gender,date:x.created,submission:x.id})))}
export function percentile(values:number[],p:number){if(!values.length)return null;const arr=[...values].sort((a,b)=>a-b),i=(arr.length-1)*p,b=Math.floor(i);return arr[b]+(arr[Math.min(b+1,arr.length-1)]-arr[b])*(i-b)}
export function metric(rows:Row[]){
 const n=rows.length;return {n,avg:n?rows.reduce((s,x)=>s+x.rating,0)/n:null,buy:n?rows.filter(x=>x.intent>=4).length/n*100:null,
   tee:percentile(rows.filter(x=>x.tee>0).map(x=>x.tee),.5),hoodie:percentile(rows.filter(x=>x.hoodie>0).map(x=>x.hoodie),.5)};
}
export function range(rows:Row[],p:"tee"|"hoodie"){const v=rows.map(x=>x[p]).filter(x=>x>0);return {count:v.length,low:percentile(v,.25),high:percentile(v,.75),median:percentile(v,.5)}}
export function acceptance(rows:Row[],p:"tee"|"hoodie",price:number){return rows.length?rows.filter(x=>x[p]>=price).length/rows.length*100:null}
export const imageUrl=(id:string,attempt?:string)=>"/api/research?action=image&id="+encodeURIComponent(id)+(attempt?"&attempt="+encodeURIComponent(attempt):"");
export async function api(action:string,body?:any,id?:string,preview=false){
 const r=await fetch("/api/research?action="+action+(id?"&id="+encodeURIComponent(id):"")+(preview?"&preview=1":""),body===undefined?{cache:"no-store"}:{method:"POST",body:body instanceof FormData?body:JSON.stringify(body),...(body instanceof FormData?{}:{headers:{"Content-Type":"application/json"}})});
 const d:any=await r.json();if(!r.ok)throw Object.assign(new Error(d.error||"Ошибка сервера"),{status:r.status});return d;
}
