import { isMember, options } from './questionnaire.ts';

export const SHORT_SURVEY_VERSION = 5;
export const MAX_SELECTION = 5;
export const COMMENT_LIMIT = 1000;
export const cityOptions = [
 ...options.city.slice(0, 3),
 ['otherRu', 'Другой населённый пункт России'],
] as const;
export const priceBands = [
 { id: 'under3500', max: 3499, label: 'До 3 499 ₽' },
 { id: '3500-4999', max: 4999, label: '3 500–4 999 ₽' },
 { id: '5000-6499', max: 6499, label: '5 000–6 499 ₽' },
 { id: '6500-8000', max: 8000, label: '6 500–8 000 ₽' },
 { id: 'over8000', max: Infinity, label: 'Свыше 8 000 ₽' },
] as const;
export const noPurchase = 'Не готов(а) покупать';
type Band = typeof priceBands[number]['id'];
export const lastPurchaseOptions = [
 ...priceBands.map(({id,label})=>[id,label] as const),
 ['unknown','Не помню'],['never','Не покупал(а)'],
] as const;
export type LastPurchasePrice = Band | 'unknown' | 'never';
export function isLastPurchasePrice(value: unknown): value is LastPurchasePrice {
 return typeof value==='string' && lastPurchaseOptions.some(([id])=>id===value);
}
export function lastPurchaseLabel(value: LastPurchasePrice | undefined) {
 return lastPurchaseOptions.find(([id])=>id===value)?.[1] ?? 'Вопрос не задавался';
}
export type SurveyPrice = { kind: 'band'; band: Band } | { kind: 'custom'; amount: number } | { kind: 'none' };
type ShortAnswerBase = {
 age: string;
 city: string;
 shown: string[];
 selected: string[];
 price: SurveyPrice | null;
 comment: string;
};
export type ShortAnswerV4 = ShortAnswerBase & {version:4};
export type ShortAnswerV5 = ShortAnswerBase & {version:typeof SHORT_SURVEY_VERSION;lastPurchasePrice:LastPurchasePrice};
export type ShortAnswer = ShortAnswerV4 | ShortAnswerV5;
export function readStoredShortAnswer(value:unknown): ShortAnswer | null {
 if(!value || typeof value!=='object')return null;
 const data=value as Record<string,unknown>;
 if(!Array.isArray(data.shown)||!Array.isArray(data.selected))return null;
 if(data.version===4)return value as ShortAnswerV4;
 if(data.version===SHORT_SURVEY_VERSION&&isLastPurchasePrice(data.lastPurchasePrice))return value as ShortAnswerV5;
 return null;
}

export function bandFor(amount: number) {
 return priceBands.find(band => amount <= band.max)?.id;
}

export function priceLabel(price: SurveyPrice | null) {
 if(!price)return 'Вопрос пропущен';
 if(price.kind==='none')return noPurchase;
 if(price.kind==='custom')return price.amount.toLocaleString('ru-RU')+' ₽';
 return priceBands.find(band=>band.id===price.band)?.label;
}

export function parsePrice(value: unknown): SurveyPrice | null {
 if(!value || typeof value!=='object')return null;
 const data=value as Record<string,unknown>;
 const keys=Object.keys(data).length;
 if(data.kind==='none' && keys===1)return {kind:'none'};
 if(data.kind==='custom' && keys===2 && typeof data.amount==='number' && Number.isSafeInteger(data.amount) && data.amount>0)
  return {kind:'custom',amount:data.amount};
 const band=priceBands.find(option=>option.id===data.band);
 if(data.kind==='band' && keys===2 && band)return {kind:'band',band:band.id};
 return null;
}

export function parseShortAnswer(value: unknown, shown: string[]): ShortAnswerV5 | null {
 if(!value || typeof value!=='object' || !shown.length)return null;
 const data=value as Record<string,unknown>;
 const {age,city,selected,none,comment,lastPurchasePrice}=data;
 if(data.version!==SHORT_SURVEY_VERSION || !isLastPurchasePrice(lastPurchasePrice) || typeof age!=='string' || typeof city!=='string' || !isMember(age,options.age) || !isMember(city,cityOptions))return null;
 if(!Array.isArray(selected) || selected.length>MAX_SELECTION || new Set(selected).size!==selected.length || selected.some(id=>!shown.includes(id)))return null;
 if(none!==!selected.length || typeof comment!=='string' || comment.length>COMMENT_LIMIT)return null;
 const price=parsePrice(data.price);
 if(selected.length ? !price : data.price!==null)return null;
 return {version:SHORT_SURVEY_VERSION,age,city,shown,selected,price,lastPurchasePrice,comment:comment.trim()};
}
