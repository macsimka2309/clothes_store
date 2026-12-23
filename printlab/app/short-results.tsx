"use client";
import {priceBands, noPurchase, cityOptions, priceLabel,lastPurchaseOptions,lastPurchaseLabel} from './short-survey';
import {shortMetrics} from './short-metrics';
export {shortCsvRows} from './short-metrics';
import {options} from './questionnaire';
import {genders,percent,printLabel,type Workspace,type Submission} from './types';

export function ShortResults({ws,selected,onSelect}:{ws:Workspace;selected:string;onSelect:(id:string)=>void}) {
 const {byPrint,prices,purchases,purchaseTotals}=shortMetrics(ws.submissions);
 const groups=['all',...Object.keys(genders)];
 const priceRows=[...priceBands,{id:'none',label:noPurchase},{id:'skipped',label:'Вопрос пропущен'}];
 const prints=ws.prints.filter(print=>(!print.retired||byPrint.has(print.id))&&(selected==='all'||selected===print.id));
 return <section className="panel results-short">
  <div className="section-title row-title"><div><h2>Короткий опрос</h2><p>Показы и выборы в завершённых анкетах</p></div>
   <select aria-label="Принт в результатах короткого опроса" value={selected} onChange={event=>onSelect(event.target.value)}>
    <option value="all">Все принты</option>{ws.prints.filter(print=>!print.retired||byPrint.has(print.id)).map(print=><option key={print.id} value={print.id}>{printLabel(print)}</option>)}
   </select>
  </div>
  <div className="table-scroll"><table><thead><tr><th>Принт</th><th>Показы</th><th>Выборы</th><th>Доля выбора</th></tr></thead>
  <tbody>{prints.map(print=>{
   const counts=byPrint.get(print.id)??{shown:0,chosen:0};
   return <tr key={print.id}><td>{printLabel(print)}</td><td>{counts.shown}</td><td>{counts.chosen}</td><td>{percent(counts.shown?100*counts.chosen/counts.shown:null)}</td></tr>;
  })}</tbody></table></div>
  <div className="section-title separated"><h3>Стоимость последней купленной футболки</h3><p>Количество и доля среди ответивших на вопрос (анкета v5), включая «Не помню» и «Не покупал(а)». Исторические анкеты без этого вопроса исключены.</p></div>
  <div className="table-scroll"><table><thead><tr><th>Ответ</th>{groups.map(group=><th key={group}>{genders[group]??'Все'} (n={purchaseTotals.get(group)??0})</th>)}</tr></thead>
   <tbody>{lastPurchaseOptions.map(([id,label])=><tr key={id}><td>{label}</td>{groups.map(group=>{const n=purchases.get(group)?.get(id)??0;const total=purchaseTotals.get(group)??0;return <td key={group}>{n} · {percent(total?100*n/total:null)}</td>})}</tr>)}</tbody>
  </table></div>
  <div className="section-title separated"><h3>Максимальная цена за футболку</h3></div>
  <div className="table-scroll"><table><thead><tr><th>Ответ</th>{groups.map(group=><th key={group}>{genders[group]??'Все'}</th>)}</tr></thead>
   <tbody>{priceRows.map(({id,label})=><tr key={id}><td>{label}</td>{groups.map(group=><td key={group}>{prices.get(group)?.get(id)??0}</td>)}</tr>)}</tbody>
  </table></div>
 </section>;
}

export function ShortDetails({submission,ws}:{submission:Submission;ws:Workspace}) {
 const answer=submission.short;
 if(!answer)return null;
 const titles=answer.selected.map(id=>ws.prints.find(print=>print.id===id)?.title??id);
 return <div>
  <h3>Короткий опрос</h3>
  <p>{options.age.find(([id])=>id===answer.age)?.[1]} · {cityOptions.find(([id])=>id===answer.city)?.[1]}</p>
  <p>{titles.length?titles.join(', '):'Ни один принт не подходит'}</p>
  <p>Последняя покупка: {lastPurchaseLabel(answer.version===5?answer.lastPurchasePrice:undefined)}</p>
  <p>Максимальная цена: {priceLabel(answer.price)}</p>
  {answer.comment&&<blockquote>{answer.comment}</blockquote>}
 </div>;
}
