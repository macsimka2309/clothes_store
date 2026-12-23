import { STUDY_TITLE, STUDY_DESCRIPTION, TEE_PRICE_POINTS } from '../app/questionnaire';
import { DatabaseSync } from 'node:sqlite';
import { mkdirSync, chmodSync } from 'node:fs';
import { resolve, join } from 'node:path';

type Study = {id:string; title:string; description:string; status:number; tee_prices:string; hoodie_prices:string; created:string; print_limit:number|null};
let db:DatabaseSync | undefined;
export const STUDY_ID = 'b3c4c6c9-11cc-4060-9ea0-a816dde97584';
export function database(){
 if(db)return db;
 const dir=resolve(process.env.PRINTLAB_DATA_DIR||'./data');mkdirSync(dir,{recursive:true,mode:0o700});
 const filename=join(dir,'printlab.sqlite3');
 db=new DatabaseSync(filename);
 chmodSync(filename,0o600);
 db.exec(`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;
 CREATE TABLE IF NOT EXISTS studies(id TEXT PRIMARY KEY,title TEXT NOT NULL,description TEXT NOT NULL,status INTEGER NOT NULL CHECK(status IN(0,1)),tee_prices TEXT NOT NULL,hoodie_prices TEXT NOT NULL,created TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS prints(id TEXT PRIMARY KEY,study TEXT NOT NULL REFERENCES studies(id),title TEXT NOT NULL,description TEXT NOT NULL,active INTEGER NOT NULL CHECK(active IN(0,1)),mime TEXT NOT NULL,image BLOB NOT NULL,created TEXT NOT NULL,retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN(0,1)));
 CREATE INDEX IF NOT EXISTS prints_study_idx ON prints(study);
 CREATE TABLE IF NOT EXISTS submissions(id TEXT PRIMARY KEY,study TEXT NOT NULL REFERENCES studies(id),gender TEXT NOT NULL,payload TEXT NOT NULL,created TEXT NOT NULL);
 CREATE INDEX IF NOT EXISTS submissions_study_idx ON submissions(study);`);
 db.exec('BEGIN IMMEDIATE');
 try {
  const printColumns=db.prepare('PRAGMA table_info(prints)').all();
  if(!printColumns.some(c=>c.name==='retired'))db.exec('ALTER TABLE prints ADD COLUMN retired INTEGER NOT NULL DEFAULT 0 CHECK(retired IN(0,1))');
  const studyColumns=db.prepare('PRAGMA table_info(studies)').all();
  if(!studyColumns.some(c=>c.name==='print_limit'))db.exec('ALTER TABLE studies ADD COLUMN print_limit INTEGER CHECK(print_limit > 0)');
  db.exec(`
   CREATE TABLE IF NOT EXISTS survey_attempts(
    id TEXT PRIMARY KEY, study TEXT NOT NULL REFERENCES studies(id)
   );
   CREATE TABLE IF NOT EXISTS survey_impressions(
    attempt TEXT NOT NULL REFERENCES survey_attempts(id),
    print TEXT NOT NULL REFERENCES prints(id),
    position INTEGER NOT NULL,
    PRIMARY KEY(attempt, print),
    UNIQUE(attempt, position)
   );
   CREATE INDEX IF NOT EXISTS survey_impressions_print_idx ON survey_impressions(print);
  `);
  db.prepare('INSERT OR IGNORE INTO studies (id,title,description,status,tee_prices,hoodie_prices,created) VALUES(?,?,?,?,?,?,?)').run(STUDY_ID,STUDY_TITLE,STUDY_DESCRIPTION,0,JSON.stringify(TEE_PRICE_POINTS),'[3990,4990,5990,6990,8990]','2026-12-22T04:22:02.869Z');
  db.exec('COMMIT');
 } catch(e) {
  db.exec('ROLLBACK');
  db.close();
  db=undefined;
  throw e;
 }
 return db;
}
export function getStudy(id=STUDY_ID){return database().prepare('SELECT * FROM studies WHERE id=?').get(id) as Study|undefined;}
export function lists(id:string){return database().prepare('SELECT id,title,description,active,created,retired FROM prints WHERE study=? ORDER BY created DESC,id').all(id) as Array<{id:string,title:string,description:string,active:number,created:string,retired:number}>;}
export function transaction<T>(fn:()=>T):T{const d=database();d.exec('BEGIN IMMEDIATE');try{const result=fn();d.exec('COMMIT');return result;}catch(e){d.exec('ROLLBACK');throw e;}}

/** Both legacy array payloads and versioned payloads hold immutable references to rated prints. */
export function hasPrintResponses(study:string,id:string){
 const d=database();
 if(d.prepare('SELECT 1 FROM survey_impressions WHERE print=? LIMIT 1').get(id))return true;
 const rows=d.prepare('SELECT payload FROM submissions WHERE study=?').all(study) as {payload:string}[];
 return rows.some(({payload})=>{const parsed=JSON.parse(payload),answers=Array.isArray(parsed)?parsed:parsed.answers;return (answers??[]).some((a:{id:string})=>a.id===id)||(!Array.isArray(parsed)&&(parsed.questionnaire?.preferences?.favorite===id||((parsed.version===4||parsed.version===5)&&(parsed.shown?.includes(id)||parsed.selected?.includes(id)))))});
}
