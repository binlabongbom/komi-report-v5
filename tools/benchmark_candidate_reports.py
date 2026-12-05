"""Fresh-process, source-only comparison using the existing synthetic Users seed.

No installed/customer DB, network, Collector, executable build or release. Each
sample opens a new private copy of one hash-checked deterministic fixture. All
invariants/workbook checks are outside elapsed timings. This measures library
entry paths, not installed UI latency or cold OS disk caches.
"""
from __future__ import annotations
import argparse
import ast
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import gc
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from threading import Event
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / 'tools/benchmark_users_pipeline.py'
SUPPORT_FILES = {'source/tests/excel_export_fixture.py', 'source/tests/test_report_excel_export.py'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(*args, data=None):
    return subprocess.check_output(['git', '-C', str(ROOT), *args], input=data)


def materialize(ref, destination):
    entries = []
    for line in git('ls-tree', '-r', ref, '--', 'source').decode().splitlines():
        meta, path = line.split('\t'); mode, kind, blob = meta.split()
        if Path(path).suffix not in {'.py', '.qss'} or ('tests' in Path(path).parts and path not in SUPPORT_FILES):
            continue
        assert kind == 'blob' and mode in {'100644', '100755'} and '..' not in Path(path).parts
        entries.append((path, blob))
    raw = git('cat-file', '--batch', data=''.join(b+'\n' for _, b in entries).encode())
    pos, hashes = 0, {}
    for path, blob in entries:
        end = raw.index(b'\n', pos); header = raw[pos:end].decode().split(); size = int(header[2]); pos = end+1
        payload = raw[pos:pos+size]; pos += size+1
        assert header[:2] == [blob, 'blob'] and hashlib.sha1(b'blob '+str(size).encode()+b'\0'+payload).hexdigest() == blob
        target = destination/path; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(payload)
        hashes[path] = blob
    assert pos == len(raw)
    return hashes


def isolated(tree, runtime):
    for key in tuple(os.environ):
        if key.startswith('KOMI_') or key in {'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'}:
            del os.environ[key]
    home = runtime/'home'; home.mkdir(parents=True)
    config = runtime/'runtime.toml'; config.write_text('# disposable benchmark only\n')
    values = {'APP_HOME':str(runtime), 'DB_PATH':str(runtime/'bootstrap.sqlite3'),
              'RUNTIME_CONFIG':str(config), 'LOG_DIR':str(runtime/'logs'),
              'PEER_SYNC_STATE_FILE':str(runtime/'peer-state.json')}
    for prefix in ('KOMI_', 'KOMI_V53_'):
        os.environ.update({prefix+k:v for k,v in values.items()})
    os.environ.update(KOMI_PROJECT_ROOT=str(tree), KOMI_SOURCE_ROOT=str(tree/'source'),
        KOMI_V46_DATABASE=str(runtime/'absent-legacy.sqlite3'), KOMI_DISCOVERY_DISABLED='1',
        HOME=str(home), USERPROFILE=str(home), APPDATA=str(home/'Roaming'), LOCALAPPDATA=str(home/'Local'),
        QT_QPA_PLATFORM='offscreen', TZ='Asia/Bangkok', PYTHONDONTWRITEBYTECODE='1')
    sys.path[:0] = [str(tree/'source'), str(tree/'source/tests'), str(ROOT/'tools')]
    blocked = []
    def guard(event, _args):
        if event.startswith('socket.') or event in {'subprocess.Popen', 'os.system'}:
            blocked.append(event)
            raise PermissionError('Synthetic report measurement forbids network and child processes')
    sys.addaudithook(guard)
    return blocked


def rates(seed, printers):
    result = [10, 25, 50]
    random.Random(seed).shuffle(result)
    return result[:printers]


def seed_fixture(args):
    blocked = isolated(args.tree, args.runtime)
    import database
    from excel_export_fixture import report_for
    from services.billing_ledger import post_daily_record
    from services.daily_cache import DailyCacheStore
    from services.device_config import DeviceConfigRepository
    from services.pricing import PriceList, PricingRepository
    from services.subject_history import SubjectDailyCacheStore
    from i18n import set_language
    # Reuse the reviewed seed function; do not import its top-level CLI/mode loop.
    node = next(n for n in ast.parse(GENERATOR.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'seed')
    selected = iter(rates(args.seed, args.printers))
    def price_list(*_):
        value = next(selected)/100
        return PriceList(value, value, value, value)
    scope = dict(RUNTIME=args.runtime, database=database, report_for=report_for,
        DeviceConfigRepository=DeviceConfigRepository, PricingRepository=PricingRepository,
        PriceList=price_list, DailyCacheStore=DailyCacheStore, SubjectDailyCacheStore=SubjectDailyCacheStore,
        post_daily_record=post_daily_record, set_language=set_language, date=date, timedelta=timedelta, json=json)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(GENERATOR), 'exec'), scope)
    folder, path, period, raw_rows = scope['seed'](args.users, args.printers, args.days)
    with closing(sqlite3.connect(path)) as conn, conn:
        for table in ('daily_subject_records', 'daily_raw_counter_records'):
            conn.execute(f"UPDATE {table} SET subject_id=printf('%03d',CAST(subject_id AS INTEGER)) WHERE subject_id<>''")
        conn.commit()
        assert conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0
        conn.execute('PRAGMA journal_mode=DELETE')
    assert not blocked
    expected = {'users':args.users,'printers':args.printers,'days':args.days,'seed':args.seed,
        'unit_cents':rates(args.seed,args.printers),'period':list(period),'raw_rows':raw_rows,
        'pages':args.users*args.printers*args.days*8,
        'total_cents':args.users*args.days*8*sum(rates(args.seed,args.printers))}
    return {'database':str(path),'database_sha256':sha(path),'expected':expected,'generator_sha256':sha(GENERATOR)}


def money(value):
    assert value is not None
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def verify_snapshot(snapshot, expected):
    users, printers, days = (expected[k] for k in ('users','printers','days'))
    rows = snapshot.data['prepared_models']['users']
    assert len(rows) == users and not snapshot.data['prepared_models']['public_users']
    assert sum(r['usage'] for r in rows) == expected['pages']
    assert {s.subject_id for s in snapshot.data['subjects']} == {f'{n:03d}' for n in range(users)}
    assert all(r['usage'] == printers*days*8 and r['print'] == r['copy'] == printers*days*4 for r in rows)
    for row in rows:
        assert len(row['by_slot']) == printers
        for slot, data in row['by_slot'].items():
            assert data['total'] == days*8 and data['cost_available']
            assert money(data['cost']) == Decimal(days*8*expected['unit_cents'][int(slot)])/100
    daily = snapshot.data['daily_records']
    start = date.fromisoformat(expected['period'][0])
    assert {r.period_start for r in daily} == {start+timedelta(days=n) for n in range(days)}
    assert all(r.total == users*8 and r.period_start == r.period_end for r in daily)
    assert sum(money(r.net_cost) for r in daily) == Decimal(expected['total_cents'])/100
    from profile_report_users import canonical_hash
    return canonical_hash(snapshot)['sha256']


def verify_book(path, expected):
    from openpyxl import load_workbook
    from profile_report_users import canonical_hash
    book = load_workbook(path, data_only=True)
    try:
        people = list(book['Users'].iter_rows(min_row=5, values_only=True))
        assert len(people) == expected['users'] and sum(r[-2] for r in people) == expected['pages']
        assert {r[2] for r in people} == {f'{n:03d}' for n in range(expected['users'])}
        assert all(book['Users'].cell(r,3).data_type == 's' for r in range(5,5+expected['users']))
        for slot in range(expected['printers']):
            assert all(money(r[27+slot*25]) == Decimal(expected['days']*8*expected['unit_cents'][slot])/100 for r in people)
        machine = list(book['Printer usage'].iter_rows(min_row=5,values_only=True))
        assert len(machine) == expected['printers']
        assert sorted(r[-3] for r in machine) == [expected['users']*expected['days']*8]*expected['printers']
        assert sum(money(r[-2]) for r in machine) == Decimal(expected['total_cents'])/100
        daily = list(book['Daily usage'].iter_rows(min_row=5,values_only=True))
        start = date.fromisoformat(expected['period'][0])
        assert [r[0].date() for r in daily] == [start+timedelta(days=n) for n in range(expected['days'])]
        cells = [{'title':s.title,'cells':[[(c.value,c.data_type,c.number_format,c.style_id) for c in r] for r in s],
                  'merged':sorted(str(m) for m in s.merged_cells),'freeze':s.freeze_panes,'filter':s.auto_filter.ref,
                  'widths':{k:v.width for k,v in s.column_dimensions.items()}} for s in book]
        return canonical_hash(cells)['sha256']
    finally:
        book.close()


def sample(args):
    blocked = isolated(args.tree,args.runtime)
    import database
    from services.daily_cache import DailyCacheStore
    from services.subject_history import SubjectDailyCacheStore
    from services.device_config import DeviceConfigRepository
    from services.report_snapshot import SnapshotDataCache, load_report_snapshot
    from services.report_export_job import export_report_selection
    from services.report_day_projection import DAY_PROJECTIONS
    spec = json.loads(args.fixture.read_text()); expected = spec['expected']; original = Path(spec['database'])
    assert sha(original) == spec['database_sha256']
    path = args.runtime/'sample.sqlite3'; database.set_db_path(path); database.init_db()
    shutil.copyfile(original,path)
    start,end=map(date.fromisoformat,expected['period'])
    def snapshot():
        return load_report_snapshot(1,tuple(expected['period']),cache=DailyCacheStore(args.runtime/'daily'),
            subject_cache=SubjectDailyCacheStore(args.runtime/'subjects'),repository=DeviceConfigRepository(),
            shared=SnapshotDataCache(),cancelled=Event(),database_path=path)
    # Untimed import/OS/SQLite warmup; cold refers only to derived day projections.
    verify_snapshot(snapshot(),expected)
    target=args.runtime/'measured.xlsx'
    export_report_selection(target,start,end,database_path=path,devices=DeviceConfigRepository().list(),
        language='en',cancelled=Event(),progress=lambda *_:None)
    verify_book(target,expected)
    # Opening the disposable clone can set its SQLite journal-mode header.
    # Complete that untimed setup before checking measured read-only stability.
    before = sha(path)
    times, hashes = {}, {}
    for phase in ('users_cold_projection','users_warm_projection','excel_export_selection'):
        if phase.endswith('cold_projection'):DAY_PROJECTIONS.clear()
        gc.collect(); began=perf_counter()
        result = export_report_selection(target,start,end,database_path=path,devices=DeviceConfigRepository().list(),
            language='en',cancelled=Event(),progress=lambda *_:None) if phase=='excel_export_selection' else snapshot()
        times[phase]=perf_counter()-began
        hashes[phase]=verify_book(result,expected) if phase=='excel_export_selection' else verify_snapshot(result,expected)
    assert sha(path)==before and sha(original)==spec['database_sha256']
    # Existing small independent oracle: known 20 versus missing None, never zero.
    from test_report_excel_export import test_user_cost_uses_each_days_evidence_and_keeps_missing_cost_unavailable
    test_user_cost_uses_each_days_evidence_and_keeps_missing_cost_unavailable(args.runtime)
    assert not blocked
    return {'seconds':times,'semantic_sha256':hashes,'fixture_sha256':spec['database_sha256'],
        'unknown_cost_oracle_passed':True,'template_unchanged':True,'measured_copy_unchanged_after_warmup':True,'blocked_operations':blocked}


def invoke(mode,tree,runtime,extra):
    command=[sys.executable,'-I',str(Path(__file__).resolve()),'--worker',mode,'--tree',str(tree),'--runtime',str(runtime),*extra]
    done=subprocess.run(command,capture_output=True,text=True,encoding='utf8',timeout=300)
    if done.returncode:raise RuntimeError(done.stderr[-5000:]+done.stdout[-1000:])
    return json.loads(done.stdout.splitlines()[-1])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker',choices=('seed','sample'));p.add_argument('--tree',type=Path);p.add_argument('--runtime',type=Path);p.add_argument('--fixture',type=Path)
    p.add_argument('--baseline-ref');p.add_argument('--current-ref',default='HEAD');p.add_argument('--output',type=Path)
    p.add_argument('--users',type=int,default=90);p.add_argument('--printers',type=int,default=3);p.add_argument('--days',type=int,default=90)
    p.add_argument('--seed',type=int,default=5316);p.add_argument('--runs',type=int,default=7);a=p.parse_args()
    if a.worker:
        print(json.dumps(seed_fixture(a) if a.worker=='seed' else sample(a)));return
    if not a.baseline_ref or a.output is None or min(a.users,a.printers,a.days,a.runs)<1 or a.printers>3:p.error('Explicit baseline/output and positive dimensions; at most three printers')
    a.output=a.output.absolute();a.output.mkdir(exist_ok=False)
    refs={'earlier':a.baseline_ref,'current':a.current_ref}; metadata={}; results={k:[] for k in refs}
    with tempfile.TemporaryDirectory(dir=a.output,prefix='runtime-') as temp:
        root=Path(temp);trees={}
        for label,ref in refs.items():
            trees[label]=root/label
            blobs=materialize(ref,trees[label]);metadata[label]={'local_commit':git('rev-parse',ref).decode().strip(),
                'source_tree':git('rev-parse',ref+':source').decode().strip(),'source_blob_map_sha256':hashlib.sha256(json.dumps(blobs,sort_keys=True).encode()).hexdigest()}
        spec=invoke('seed',trees['current'],root/'seed',['--users',str(a.users),'--printers',str(a.printers),'--days',str(a.days),'--seed',str(a.seed)])
        fixture=root/'fixture.json';fixture.write_text(json.dumps(spec));print(json.dumps({'seeded':spec['expected'],'database_bytes':Path(spec['database']).stat().st_size}),flush=True)
        for number in range(a.runs):
            order=list(refs) if number%2==0 else list(reversed(refs))
            for label in order:
                item=invoke('sample',trees[label],root/f'{label}-{number}',['--fixture',str(fixture)])
                item['run']=number;results[label].append(item);print(json.dumps({'version':label,'run':number,'seconds':item['seconds']}),flush=True)
        for phase in next(iter(results.values()))[0]['semantic_sha256']:
            assert len({r['semantic_sha256'][phase] for runs in results.values() for r in runs})==1,phase
        stats={}
        for label,runs in results.items():
            stats[label]={}
            for phase in runs[0]['seconds']:
                values=[r['seconds'][phase] for r in runs];median=statistics.median(values)
                stats[label][phase]={'median_seconds':median,'min_seconds':min(values),'max_seconds':max(values),
                    'stdev_seconds':statistics.stdev(values) if len(values)>1 else 0,'median_absolute_deviation_seconds':statistics.median(abs(v-median) for v in values)}
        result={'synthetic':True,'complete':True,'python':sys.version,'platform':sys.platform,'refs':metadata,'workload':spec['expected'],
            'fixture_sha256':spec['database_sha256'],'generator_sha256':spec['generator_sha256'],'samples':results,'statistics':stats,
            'scope':'Full pinned runtime Python sources; current test dependencies for both; fresh process/profile/copy per sample, untimed warmup; OS/file caches warm; no installed/UI/Windows speed claim'}
        (a.output/'results.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps({'complete':True,'statistics':stats}),flush=True)

if __name__=='__main__':main()
