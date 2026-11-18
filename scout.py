#!/usr/bin/env python3
"""International remote job collector for Egypt for macOS/Linux. Python 3.10+; no pip dependencies."""
import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from core import Store,export_csv,now
from sources import collect,configured_queries
from web import serve

ROOT=Path(__file__).resolve().parent
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',default=str(ROOT/'config.json'));p.add_argument('--db',default=os.environ.get('SCOUT_DB',str(ROOT/'data'/'jobs.sqlite')))
    commands=p.add_subparsers(dest='command',required=True)
    c=commands.add_parser('collect');c.add_argument('--source')
    commands.add_parser('doctor')
    commands.add_parser('metrics')
    for name in ('run','serve'):
        c=commands.add_parser(name);c.add_argument('--host',default='127.0.0.1');c.add_argument('--port',type=int,default=8765)
        if name=='run':
            c.add_argument('--interval-hours',type=float)
            c.add_argument('--wake-helper',type=Path,help='Listen for wake events from the macOS helper')
    c=commands.add_parser('export');c.add_argument('--format',choices=['json','csv'],default='csv');c.add_argument('--output',required=True)
    c=commands.add_parser('backup');c.add_argument('--output',required=True)
    c=commands.add_parser('import');c.add_argument('file')
    args=p.parse_args(argv);config=json.loads(Path(args.config).read_text());db=str(Path(args.db).expanduser().resolve())
    collection = threading.Lock()
    def once(scope=None):
        with collection:
            report=collect(config,db,only=scope or getattr(args,'source',None))
        print(json.dumps(report,indent=2),flush=True)
        return report
    if args.command=='doctor':
        print(json.dumps(dict(python=sys.version.split()[0],database=db,queries=len(configured_queries(config.get('search',{}))),provider=config.get('search',{}).get('provider'),boards=len(config.get('boards',[])),pages=len(config.get('pages',[])),brave_key_present=bool(os.environ.get('BRAVE_API_KEY')),x_enabled=config.get('x',{}).get('enabled',False),x_token_present=bool(os.environ.get('X_BEARER_TOKEN'))),indent=2));return 0
    if args.command=='collect':return 0 if once()['ok'] else 2
    if args.command in ('import','export','backup','metrics'):
        store=Store(db)
        try:
            if args.command=='metrics':
                print(json.dumps(store.metrics(), indent=2))
            elif args.command=='export':
                jobs=store.jobs();content=export_csv(jobs) if args.format=='csv' else json.dumps({'exported':now(),'jobs':jobs},indent=2,ensure_ascii=False)
                Path(args.output).write_text(content,encoding='utf-8');print(f'Exported {len(jobs)} leads')
            elif args.command=='backup':
                target_path=Path(args.output).expanduser().resolve()
                if str(target_path)==db:raise ValueError('Backup path must differ from live database')
                with sqlite3.connect(target_path) as target:store.db.backup(target)
                print('Consistent SQLite backup created')
            else:
                data=json.loads(Path(args.file).read_text());items=data.get('jobs',[]) if isinstance(data,dict) else data
                if not isinstance(items,list):raise ValueError('Import must be a list or {jobs:[...]}')
                for item in items:
                    uid,_=store.intake(item,config.get('profile',{}));store.update(uid,item.get('status'),item.get('notes'))
                    if item.get('first_seen'):store.db.execute('UPDATE jobs SET first_seen=? WHERE id=?',(item['first_seen'],uid))
                store.db.commit();store.publish_alerts();print(f'Imported {len(items)} leads')
        finally:store.close()
        return 0
    stop=threading.Event()
    refresh=threading.Event()
    wake_helper = None
    if args.command=='run':
        interval = args.interval_hours if args.interval_hours is not None else config.get('interval_hours',4)
        if interval<1:raise ValueError('Interval must be at least one hour')
        if args.wake_helper:
            signal.signal(signal.SIGHUP, lambda *_: refresh.set())
            wake_helper = subprocess.Popen([str(args.wake_helper),'--watch-wake'],
                                           stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            def watch_wake():
                for line in wake_helper.stdout:
                    if line.strip() == 'wake':
                        refresh.set()
                if not stop.is_set():
                    # Let launchd restart both processes when the wake observer exits unexpectedly.
                    os.kill(os.getpid(),signal.SIGTERM)
            threading.Thread(target=watch_wake,daemon=True).start()
        def loop():
            while not stop.is_set():
                try:once()
                except Exception as e:print(type(e).__name__+': '+str(e),file=sys.stderr,flush=True)
                refresh.wait(interval*3600)
                refresh.clear()
        threading.Thread(target=loop,daemon=True).start()
    try:serve(db,args.host,args.port,once,config.get('profile',{}))
    finally:
        stop.set()
        refresh.set()
        if wake_helper:
            wake_helper.stdin.close()
            try:
                wake_helper.wait(timeout=3)
            except subprocess.TimeoutExpired:
                wake_helper.kill()
                wake_helper.wait()
            wake_helper.stdout.close()
    return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except KeyboardInterrupt:pass
    except Exception as e:print('Error: '+str(e),file=sys.stderr);raise SystemExit(1)
