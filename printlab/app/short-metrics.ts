import {bandFor, priceLabel, isLastPurchasePrice, lastPurchaseLabel} from './short-survey.ts';
import {genders,type Workspace,type Submission} from './types.ts';

export function shortMetrics(submissions: Submission[]) {
 const byPrint=new Map<string,{shown:number;chosen:number}>();
 const prices=new Map<string,Map<string,number>>();
 const purchases=new Map<string,Map<string,number>>();
 const purchaseTotals=new Map<string,number>();
 for(const {short,gender} of submissions) {
  if(!short)continue;
  const selected=new Set(short.selected);
  for(const id of short.shown) {
   const row=byPrint.get(id)??{shown:0,chosen:0};
   row.shown++;
   if(selected.has(id))row.chosen++;
   byPrint.set(id,row);
  }
  const price=short.price;
  const key=!price?'skipped':price.kind==='none'?'none':price.kind==='band'?price.band:bandFor(price.amount)!;
  for(const group of ['all',gender]) {
   const counts=prices.get(group)??new Map<string,number>();
   counts.set(key,(counts.get(key)??0)+1);
   prices.set(group,counts);
   if(short.version===5&&isLastPurchasePrice(short.lastPurchasePrice)){
    const actual=purchases.get(group)??new Map<string,number>();
    const key=short.lastPurchasePrice;
    actual.set(key,(actual.get(key)??0)+1);
    purchases.set(group,actual);
    purchaseTotals.set(group,(purchaseTotals.get(group)??0)+1);
   }
  }
 }
 return {byPrint,prices,purchases,purchaseTotals};
}

export function shortCsvRows(ws:Workspace) {
 return [
  ['ID анкеты','Дата','Версия анкеты','Пол','Возраст','Населённый пункт','ID показанных принтов','ID выбранных принтов',
   'Тип ценового ответа','Ценовой диапазон','Своя сумма, ₽','Комментарий','Стоимость последней футболки'],
  ...ws.submissions.flatMap(({short,id,created,gender})=>{
   if(!short)return [];
   const {price}=short;
   return [[id,created,short.version,genders[gender],short.age,short.city,short.shown.join(' | '),short.selected.join(' | '),
    price?.kind??'skipped',price?.kind==='band'?priceLabel(price):'',price?.kind==='custom'?price.amount:'',short.comment,short.version===5?lastPurchaseLabel(short.lastPurchasePrice):'']];
  }),
 ];
}
