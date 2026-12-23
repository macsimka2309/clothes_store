import { database } from './database';
import { randomInt } from 'node:crypto';

type SurveyPrint = { id: string; title: string; description: string };

export function attemptStudy(id: string) {
 return database().prepare('SELECT study FROM survey_attempts WHERE id=?').get(id)?.study;
}

export function shownPrints(attempt: string) {
 return database().prepare(`
  SELECT p.id, p.title, p.description
  FROM survey_impressions i JOIN prints p ON p.id=i.print
  WHERE i.attempt=? ORDER BY i.position
 `).all(attempt) as SurveyPrint[];
}

export function selectPrints(study: string, limit: number | null) {
 const ordered = database().prepare(`
  SELECT p.id, p.title, p.description,
   (SELECT count(*) FROM survey_impressions i WHERE i.print=p.id) AS impressions
  FROM prints p WHERE p.study=? AND p.active=1 AND p.retired=0
  ORDER BY impressions, random()
 `).all(study) as (SurveyPrint & { impressions: number })[];
 const selected = ordered.slice(0, limit ?? ordered.length).map(({ id, title, description }) => ({ id, title, description }));
 for(let index=selected.length-1;index>0;index--) {
  const swap=randomInt(index+1);
  [selected[index],selected[swap]]=[selected[swap],selected[index]];
 }
 return selected;
}

export function recordImpressions(attempt: string, study: string, prints: SurveyPrint[]) {
 const db=database();
 db.prepare('INSERT INTO survey_attempts(id,study) VALUES(?,?)').run(attempt,study);
 const insert=db.prepare('INSERT INTO survey_impressions(attempt,print,position) VALUES(?,?,?)');
 prints.forEach(({id},position)=>insert.run(attempt,id,position));
}
