"""Run locally. Dry run by default. No files containing data or credentials."""
import argparse
import getpass
import hashlib
import json
import ssl
import sys
from contextlib import ExitStack
from pathlib import Path

import pymysql

LXX = ('lxxVerses', 'lxxWords', 'lxxUnitWords', 'lxxUnitRanges')
BREAK = 'translationBreakdowns'
FIELDS = {
    'definitions': 'id lex nakedLex lexUnique vocal simplifiedVocal hits lxx lemmas forms',
    'lxxVerses': 'loc usfm',
    'lxxUnitRanges': 'id originalLoc',
    'lxxUnitWords': 'id scopeMap',
    'lxxWords': ('id bookId chapter verse wordNumber verseNumber form lemma fullParsing pos '
                 'morphPos type mood aspect voice person case gender number attribute definitionId'),
    BREAK: 'id breakdown createdAt versionId definitionId'
}
HOST = 'group-{}.cmrypjnyrjea.us-east-1.rds.amazonaws.com'


def require(condition, message):
    if not condition:
        raise SystemExit('STOP: ' + message)


class RDSConnection(pymysql.connections.Connection):
    def _request_authentication(self):
        require(self.ssl and self.server_capabilities & pymysql.constants.CLIENT.SSL,
                'TLS required before authentication')
        return super()._request_authentication()


def connect(stage, ca):
    user = input(stage + ' MySQL username: ').strip()
    require(user and sys.stdin.isatty(), 'use an interactive terminal')
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    conn = RDSConnection(host=HOST.format(stage), port=3306, database='BibleTags',
                           user=user, password=getpass.getpass(stage+' password: '),
                           ssl=ctx, autocommit=True, charset='utf8mb4',
                           connect_timeout=15, read_timeout=180, write_timeout=180)
    require(isinstance(conn._sock,ssl.SSLSocket), 'TLS required')
    with conn.cursor() as c:
        c.execute("SET SESSION time_zone='+00:00', sql_mode='STRICT_ALL_TABLES,NO_AUTO_VALUE_ON_ZERO'")
        c.execute('SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        c.execute('SET SESSION innodb_lock_wait_timeout=10')
    return conn


def rows(db, sql, args=None):
    with db.cursor() as c:
        c.execute(sql, args)
        return c.fetchall()


def schema(db, table):
    cols = rows(db, """SELECT COLUMN_NAME,COLUMN_TYPE,COLLATION_NAME,IS_NULLABLE,COLUMN_KEY,EXTRA
        FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name=%s
        ORDER BY ORDINAL_POSITION""",(table,))
    require({x[0] for x in cols} == set(FIELDS[table].split()), 'unexpected columns in '+table)
    require([x[0] for x in cols if x[4]=='PRI']==['loc' if table=='lxxVerses' else 'id'],
            'unexpected primary key in '+table)
    require(rows(db,'SELECT ENGINE FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=%s',
                 (table,)) == (('InnoDB',),), 'requires InnoDB')
    return cols


def reconcile(src, dst, needed, expected, apply):
    require(schema(src,'definitions')==schema(dst,'definitions'),'definitions schema mismatch')
    require(not rows(dst, """SELECT 1 FROM information_schema.triggers
        WHERE trigger_schema=DATABASE() AND event_object_table='definitions' LIMIT 1"""),
        'staging definitions trigger')
    source, target = [dict(rows(db,'SELECT id,lex FROM definitions')) for db in (src,dst)]
    missing = sorted(needed-target.keys())
    conflicts = [i for i in needed & source.keys() & target.keys() if source[i]!=target[i]]
    print('Required LXX IDs',len(needed),'missing in production',len(needed-source.keys()))
    print('Staging-only IDs retained',len(target.keys()-source.keys()))
    print('Shared LXX headword conflicts',len(conflicts))
    print('Definitions to insert',len(missing),flush=True)
    require(needed <= source.keys(),'unresolved production references')
    require(not conflicts,'review conflicting headwords')
    require(len(missing)==expected,'unexpected missing definition count')
    if not apply:
        return
    fields=FIELDS['definitions'].split()
    names=','.join('`'+f+'`' for f in fields)
    insert='INSERT INTO definitions ('+names+') VALUES ('+','.join(['%s']*len(fields))+')'
    for start in range(0,len(missing),200):
        ids=missing[start:start+200]
        q='SELECT '+names+' FROM definitions WHERE id IN %s ORDER BY id'
        batch=rows(src,q,(ids,))
        require({r[0] for r in batch}==set(ids),'source batch mismatch')
        with dst.cursor() as c:
            c.executemany(insert,batch)
        require(rows(dst,q,(ids,))==batch,'definition verification failed')
    print('Verified inserted definitions',len(missing),flush=True)


def preflight(src, dst, tables, expected=None, apply=False):
    counts = {}
    for t in tables:
        require(schema(src,t)==schema(dst,t), 'schema mismatch in '+t)
        require(not rows(dst, 'SELECT 1 FROM information_schema.triggers WHERE trigger_schema=DATABASE() AND event_object_table=%s LIMIT 1',(t,)), 'staging trigger on '+t)
        counts[t]=rows(src,'SELECT COUNT(*) FROM '+t)[0][0]
        existing=rows(dst,'SELECT COUNT(*) FROM '+t)[0][0]
        print(t,'production',counts[t],'staging',existing,flush=True)
        require(not existing, 'nonempty destination '+t)
    if BREAK in tables:
        versions = rows(src,'SELECT versionId, COUNT(*) FROM translationBreakdowns GROUP BY versionId')
        print('Production versions with breakdowns',len(versions),'ESV rows',dict(versions).get('esv',0))
        if versions and tables == (BREAK,):
            q='SELECT id,languageId,versificationModel,wordDividerRegex,partialScope,extraVerseMappings,skipsUnlikelyOriginals FROM versions'
            a,b=[{x[0]:x for x in rows(db,q)} for db in (src,dst)]
            require(all(k in a and a[k]==b.get(k) for k,n in versions),'missing or incompatible translation version')
    if BREAK in tables and not counts[BREAK]:
        print('No translation breakdowns available to copy.')
    needed=set()
    lxx_ids=set()
    for t in ('lxxWords', BREAK):
        if t in tables and counts[t]:
            ids={x[0] for x in rows(src,'SELECT DISTINCT definitionId FROM '+t+' WHERE definitionId IS NOT NULL')}
            if t=='lxxWords':
                lxx_ids=ids
            needed.update(ids)
    if expected is not None:
        require('lxxWords' in tables,'requires LXX mode')
        reconcile(src,dst,lxx_ids,expected,apply)
        needed-=lxx_ids
    missing=needed-{x[0] for x in rows(dst,'SELECT id FROM definitions')}
    print('Remaining unresolved IDs',len(missing),flush=True)
    require(not missing,'resolve definition dependencies first')
    if 'lxxVerses' in tables:
        require(all(counts[t] for t in LXX),'incomplete LXX source')
    return counts


def pages(db, select, key, size, label):
    """Finish each read before writing to a different server. Stay in one snapshot."""
    last=None
    while True:
        where='' if last is None else ' WHERE '+key+' > %s'
        sql=select+where+' ORDER BY '+key+' LIMIT %s'
        try:
            page=rows(db,sql,(size,) if last is None else (last,size))
        except pymysql.err.OperationalError as error:
            if error.args[0]!=3024 or size<=16:
                raise
            size=max(16,size//2)
            print(label,'read timed out, reducing page to',size,flush=True)
            continue
        if not page:
            return
        last=page[-1][0]
        yield page
        if len(page)<size:
            return


def transfer(src,dst,table,expected):
    fields=FIELDS[table].split()
    select='SELECT '+','.join('`'+x+'`' for x in fields)+' FROM '+table
    key='`'+fields[0]+'`'
    size={'lxxWords':2000,'lxxUnitRanges':1000,'lxxVerses':256}.get(table,128)
    insert='INSERT INTO '+table+' ('+','.join('`'+x+'`' for x in fields)+') VALUES ('+','.join(['%s']*len(fields))+')'
    def stream(db,write):
        h=hashlib.sha256()
        count=0
        label=table+(' production' if write else ' staging')
        with dst.cursor() as out:
            for page in pages(db,select,key,size,label):
                for row in page:
                    encoded=json.dumps(row,default=str,ensure_ascii=False).encode()
                    h.update(encoded+b'\n')
                    count+=1
                    if count%25000==0:
                        print(table,count,'copying' if write else 'verifying',flush=True)
                if write:
                    out.executemany(insert,page)
        return count,h.digest()
    source=stream(src,True)
    require(source[0]==expected and source==stream(dst,False),'row count or content mismatch in '+table)
    print('Verified',table,expected,flush=True)


def run(src,dst,mode,expected_uuid,expected=None):
    rows(src,'START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
    rows(dst,'START TRANSACTION READ ONLY' if mode=='check' else 'START TRANSACTION READ WRITE')
    try:
        q='SELECT DATABASE(),@@server_uuid,@@session.foreign_key_checks'
        a,b=[rows(db,q)[0] for db in (src,dst)]
        require(a[0]==b[0]=='BibleTags' and a[1]!=b[1] and b[2]==1,'wrong database, server or foreign key settings')
        require(b[1]==expected_uuid,'staging server identity mismatch')
        if expected is not None:
            print('Staging definitions before import',rows(dst,'SELECT COUNT(*) FROM definitions')[0][0],flush=True)
        tables={'check':LXX+(BREAK,), 'lxx':LXX, 'breakdowns':(BREAK,)}[mode]
        counts=preflight(src,dst,tables,expected,mode=='lxx')
        if mode=='check':
            print('Read-only check finished.')
            return
        require(sum(counts.values())>0,'nothing to copy')
        for t in tables:
            require(not rows(dst,'SELECT 1 FROM '+t+' LIMIT 1 FOR UPDATE'),'destination changed')
        for t in tables:
            if counts[t]:
                transfer(src,dst,t,counts[t])
        dst.commit()
        print('Committed verified staging rows.')
    finally:
        src.rollback()
        dst.rollback()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--ca',type=Path,required=True)
    p.add_argument('--staging-uuid',required=True)
    p.add_argument('--apply',choices=['lxx','breakdowns'],default='check')
    p.add_argument('--include-lxx-definitions',type=int,metavar='EXPECTED_MISSING')
    args=p.parse_args()
    try:
        with ExitStack() as stack:
            run(*(stack.enter_context(connect(s,args.ca)) for s in ['production','staging']),
                args.apply,args.staging_uuid,args.include_lxx_definitions)
    except Exception as e:
        code=e.args[0] if e.args and isinstance(e.args[0],int) else ''
        print('STOP',type(e).__name__,code,'Check counts before retrying. Do not share credentials.')
        sys.exit(1)
