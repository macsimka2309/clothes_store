/** Draft v0.3. Questions 8–11 repeat for every randomly ordered print. */
export const QUESTIONNAIRE_VERSION=3;
export const TEE_PRICE_POINTS=[3500,4000,4500,5000,6000,7000,8000];
export const STUDY_TITLE='Исследование спроса на футболки с принтами';
export const STUDY_DESCRIPTION='Хотим понять, какие дизайны футболок вам интересны и сколько вы готовы за них заплатить. Представьте футболку из плотной ткани с качественным принтом, нанесённым шелкографией. Это анонимное исследование, а не предложение покупки.';
export const questions=[
 [1,'gender','Как вы определяете свой пол?'],
 [2,'age','Сколько вам лет?'],
 [3,'city','В каком городе вы живёте?'],
 [4,'frequency','Сколько футболок с принтами вы купили за последние 12 месяцев?'],
 [5,'lastPrice','Сколько стоила последняя купленная вами футболка с принтом?'],
 [6,'categoryIntent','Насколько вероятно, что вы купите футболку с принтом в ближайшие 3 месяца?'],
 [7,'directions','Какие художественные направления на футболках вам интересны?'],
 [8,'rating','Насколько вам нравится этот принт?'],
 [9,'intent','Насколько вероятно, что вы купили бы футболку с этим принтом при подходящей вам цене?'],
 [10,'tee','Какую максимальную цену вы готовы заплатить за футболку с этим принтом?'],
 [11,'comment','Что нравится или не нравится в этом дизайне?'],
 [12,'favorite','Какой из показанных принтов вы бы выбрали для себя?'],
 [13,'tooCheap','При какой цене футболка показалась бы подозрительно дешёвой?'],
 [14,'cheap','При какой цене футболка была бы выгодной покупкой?'],
 [15,'expensive','При какой цене она показалась бы дорогой, но вы ещё рассмотрели бы покупку?'],
 [16,'tooExpensive','При какой цене футболка стала бы слишком дорогой для покупки?'],
 [17,'fitColor','Какой крой и цвет футболки вы предпочитаете?'],
 [18,'quality','Какие характеристики футболки наиболее важны для вас?'],
 [19,'barriers','Что может помешать вам купить такую футболку?']
] as const;
export type Option=readonly [string,string];
export const options={
 gender:[['male','Мужчина'],['female','Женщина'],['other','Другой вариант'],['skip','Не хочу указывать']],
 age:[['under18','Младше 18'],['18-24','18–24'],['25-34','25–34'],['35-44','35–44'],['45plus','45 и старше']],
 city:[['moscow','Москва'],['spb','Санкт-Петербург'],['million','Другой город РФ с населением от 1 млн'],['otherRu','Другой город / населённый пункт РФ'],['outsideRu','За пределами России']],
 frequency:[['0','Ни одной'],['1','Одну'],['2-3','2–3'],['4-6','4–6'],['7plus','7 и более']],
 lastPrice:[['under1500','Менее 1 500 ₽'],['1500-2999','1 500–2 999 ₽'],['3000-4499','3 000–4 499 ₽'],['4500-5999','4 500–5 999 ₽'],['6000-7999','6 000–7 999 ₽'],['8000plus','8 000 ₽ и более'],['unknown','Не помню'],['never','Не покупал(а)']],
 intent:[['1','Точно не куплю'],['2','Скорее не куплю'],['3','Не уверен(а)'],['4','Скорее куплю'],['5','Точно куплю']],
 directions:[['classicKnown','Знакомые мультперсонажи в классическом стиле (например, Looney Tunes)'],['streetKnown','Знакомые персонажи в hip-hop / streetwear'],['classicOriginal','Авторские персонажи в классическом мультяшном стиле'],['streetOriginal','Авторские персонажи в современной streetwear-эстетике'],['other','Другие направления'],['none','Ничего из перечисленного']],
 fit:[['regular','Обычный прямой'],['oversize','Свободный / oversize'],['fitted','Приталенный'],['any','Не имеет значения']],
 colors:[['black','Чёрный'],['white','Белый'],['gray','Серый'],['neutral','Бежевый / кремовый'],['bright','Яркие цвета'],['other','Другие'],['any','Не имеет значения']],
 quality:[['fabric','Плотность и качество ткани'],['print','Стойкость принта после стирок'],['fit','Удобная посадка'],['seams','Качество швов и пошива'],['comfort','Мягкость и комфорт'],['origin','Происхождение материалов'],['other','Другое']],
 barriers:[['price','Высокая цена'],['design','Не нравится дизайн'],['quality','Сомнения в качестве'],['fit','Риск не угадать с размером / посадкой'],['shipping','Условия доставки или возврата'],['trust','Недоверие к новому бренду'],['need','Нет потребности в футболке'],['other','Другое'],['none','Ничего не мешает']]
} as const satisfies Record<string,readonly Option[]>;
export type Profile={age:string;city:string;frequency:string;lastPrice:string;categoryIntent:string;directions:string[]};
export type Preferences={favorite:string;psm: number[]|null;fit:string;colors:string[];quality:string[];barriers:string[]};
export type Questionnaire={version:3;profile:Profile;preferences:Preferences};
export const initialProfile=():Profile=>({age:'',city:'',frequency:'',lastPrice:'',categoryIntent:'',directions:[]});
export const initialPreferences=():Preferences=>({favorite:'',psm:null,fit:'',colors:[],quality:[],barriers:[]});
export function toggleOption(values:string[],value:string,exclusive?:string,max=Infinity){
 if(values.includes(value))return values.filter(x=>x!==value);
 if(exclusive&&value===exclusive)return [value];
 const next=values.filter(x=>x!==exclusive);return next.length>=max?next:[...next,value];
}
export const isMember=(value:unknown,opts:readonly Option[])=>typeof value==='string'&&opts.some(([v])=>v===value);
const multi=(values:unknown,opts:readonly Option[],max:number,exclusive?:string):values is string[]=>Array.isArray(values)&&values.length>0&&values.length<=max&&new Set(values).size===values.length&&values.every(v=>isMember(v,opts))&&(!exclusive||!values.includes(exclusive)||values.length===1);
export function validateProfile(p:unknown):p is Profile {
 if(!p||typeof p!=='object')return false;
 const x=p as Profile;
 return isMember(x.age,options.age)&&isMember(x.city,options.city)&&isMember(x.frequency,options.frequency)&&isMember(x.lastPrice,options.lastPrice)&&isMember(x.categoryIntent,options.intent)&&multi(x.directions,options.directions,6,'none');
}
export const moneyValid=(x:unknown):x is number=>typeof x==='number'&&Number.isInteger(x)&&x>=0&&x<=100000;
export function validatePSM(x:unknown):x is number[] {
 return Array.isArray(x)&&x.length===4&&x.every(v=>moneyValid(v)&&v>0)&&x.every((v,i)=>!i||v>=x[i-1]);
}
export function validatePreferences(p:unknown,ids:Set<string>):p is Preferences {
 if(!p||typeof p!=='object')return false;
 const x=p as Preferences;
 return (x.favorite==='none'?x.psm===null:ids.has(x.favorite)&&validatePSM(x.psm))&&isMember(x.fit,options.fit)&&multi(x.colors,options.colors,7,'any')&&multi(x.quality,options.quality,3)&&multi(x.barriers,options.barriers,9,'none');
}
export function parseQuestionnaire(value:unknown,ids:Set<string>):Questionnaire|null {
 if(!value||typeof value!=='object')return null;
 const x=value as Questionnaire;
 if(x.version!==QUESTIONNAIRE_VERSION||!validateProfile(x.profile)||!validatePreferences(x.preferences,ids))return null;
 const p=x.profile,s=x.preferences;
 return {version:3,profile:{age:p.age,city:p.city,frequency:p.frequency,lastPrice:p.lastPrice,categoryIntent:p.categoryIntent,directions:[...p.directions]},preferences:{favorite:s.favorite,psm:s.psm?[...s.psm]:null,fit:s.fit,colors:[...s.colors],quality:[...s.quality],barriers:[...s.barriers]}};
}
export function targetSegment(p:Profile){return ['18-24','25-34','35-44'].includes(p.age)&&['moscow','spb','million'].includes(p.city)}
export const labelOf=(key:keyof typeof options,value:string)=>options[key].find(([v])=>v===value)?.[1]??value;
