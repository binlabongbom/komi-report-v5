"""Interleave synthetic Users snapshot/table measurements against a local Git ref.

The reference supplies only report_subject_names.py; all other reader, model and
UI code is identical between variants. Uses disposable SQLite data, frozen test
postings, fresh request caches and existing day projections. Hashing/verification
is outside timings. No customer data, service, network or child process is used
while measuring. Run from the checkout with source/.venv/bin/python.
"""
from datetime import date, timedelta
import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import subprocess
import statistics
import sys
import tempfile
from threading import Event
from types import ModuleType
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--compare-ref', required=True, help='Local Git reference for the prior name-index implementation')
parser.add_argument('--runs', type=int, default=5)
parser.add_argument('--workload', action='append', help='Synthetic users,printers,days; repeat for multiple sizes')
parser.add_argument('--output', type=Path, required=True, help='New JSON evidence file')
args = parser.parse_args()
try:
    workloads = [tuple(map(int, item.split(','))) for item in args.workload] if args.workload else [(3,1,7),(90,3,30),(90,3,90)]
    assert args.runs >= 1 and all(len(item)==3 and min(item)>0 and item[1]<=3 for item in workloads)
except (ValueError, AssertionError):
    parser.error('Use positive users,printers,days and runs; at most three printers')
if args.output.exists():
    parser.error('Output must be a new file')
# This local, read-only Git call precedes the measurement audit guard.
baseline_source = subprocess.run(['git','show',f'{args.compare_ref}:source/services/report_subject_names.py'],
                                 cwd=ROOT, check=True, capture_output=True).stdout
head = subprocess.run(['git','rev-parse','HEAD'], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
source_sha256 = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in
                 (ROOT/'source/services/report_subject_names.py', ROOT/'source/services/report_models.py',
                  ROOT/'source/services/report_snapshot.py', ROOT/'source/ui/cloud_reports.py')}
temporary = tempfile.TemporaryDirectory(prefix='komi-synthetic-users-')
RUNTIME = Path(temporary.name)
os.environ.update(KOMI_APP_HOME=str(RUNTIME), KOMI_DB_PATH=str(RUNTIME/'bootstrap.db'),
                  KOMI_RUNTIME_CONFIG=str(RUNTIME/'runtime.toml'), KOMI_LOG_DIR=str(RUNTIME/'logs'),
                  KOMI_V46_DATABASE=str(RUNTIME/'absent-legacy.db'), KOMI_DISCOVERY_DISABLED='1',
                  QT_QPA_PLATFORM='offscreen', TZ='Asia/Bangkok')
sys.path[:0] = [str(ROOT/'source'), str(ROOT/'source/tests')]
blocked = []
def guard(event, args):
    if event in {'socket.connect','socket.bind','socket.sendto','socket.getaddrinfo',
                 'socket.gethostbyname','subprocess.Popen','os.system'}:
        blocked.append(event)
        raise PermissionError('Synthetic profiling forbids network/process launch')
sys.addaudithook(guard)

import database
from excel_export_fixture import report_for
from services.billing_ledger import post_daily_record
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfigRepository
from services.pricing import PriceList, PricingRepository
from services.report_day_projection import DAY_PROJECTIONS
from services import report_models, report_subject_names
from services.report_snapshot import SnapshotDataCache, load_report_snapshot
from services.subject_history import SubjectDailyCacheStore
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from ui.cloud_reports import CloudReportsWidget
from i18n import set_language

from profile_report_users import canonical_hash
baseline = ModuleType('_users_baseline_report_subject_names')
baseline.__file__ = str(ROOT/'source/services/report_subject_names.py')
sys.modules[baseline.__name__] = baseline
exec(compile(baseline_source, baseline.__file__, 'exec'), baseline.__dict__)
versions = {'baseline': baseline.build_subject_name_index,
            'current': report_subject_names.build_subject_name_index}
app = QApplication.instance() or QApplication([])

def seed(users, printers, days):
    folder = RUNTIME/f'{users}-{printers}-{days}'
    folder.mkdir()
    path = folder/'synthetic.db'
    database.set_db_path(path)
    database.init_db()
    database.set_cfg('billing_day','31')
    database.set_waste_paper_pct(0)
    set_language('en')
    report = report_for(users=users, printers=printers, days=days)
    DeviceConfigRepository().replace_all(list(report.devices))
    for slot in range(printers):
        PricingRepository().set_prices(slot, date(2026,7,1), PriceList(2,2,2,2))
    cols = ('device_slot','record_date','canonical_field','label','source_path','subject_type',
            'subject_id','subject_name','opening_value','closing_value','delta_value','reset_count',
            'sample_count','first_success','last_success','source_name','device_name_snapshot',
            'device_serial_snapshot','incomplete')
    created = '2026-07-01T09:00:00+07:00'
    with database._open() as conn:
        for slot in range(printers):
            source = {'device_identity': {'serial': f'SYNTH-{slot}', 'name': f'Fixture {slot+1}',
                                         'host': f'192.0.2.{slot+10}'},
                      'reconciliation': {'billing_safe': True}}
            for offset in range(days):
                day = date(2026,7,1)+timedelta(days=offset)
                fields = {f'counter.{op}.{color}.{paper}': users for op in ('print','copy')
                          for color in ('full_color','black') for paper in ('a3','a4')}
                fields['counter.total.total'] = users*8
                categories = {key: (key.rsplit('.',1)[1]+'_'+('color' if '.full_color.' in key else 'bw'))
                              for key in fields if key != 'counter.total.total'}
                categories['counter.total.total'] = 'no_charge'
                daily_id = conn.execute('''INSERT INTO daily_meter_records
                    (device_slot,record_date,opening_json,closing_json,delta_json,category_json,source_json,
                     first_success,last_success,sample_count,error_count,incomplete,created_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (slot,day.isoformat(),'{}','{}',json.dumps(fields),json.dumps(categories),json.dumps(source),
                     created,created,2,0,0,created)).lastrowid
                post_daily_record(daily_id, connection=conn)
                conn.executemany('''INSERT INTO daily_subject_records
                    (device_slot,record_date,subject_type,subject_id,subject_name,opening_total,closing_total,
                     delta_total,sample_count,first_success,last_success,source_json,created_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ((slot,day.isoformat(),'user',str(number),f'User {number:03d}',offset*8,(offset+1)*8,8,2,
                      created,created,json.dumps(source),created) for number in range(users)))
        def raw_values():
            for record in report.raw_counter_records:
                values = [getattr(record,key) for key in cols]
                values[1] = values[1].isoformat()
                yield (*values, 'null','[]',created,created)
        conn.executemany('INSERT INTO daily_raw_counter_records ('+','.join(cols)+
                         ',counter_review_json,counter_resolutions_json,created_at,updated_at) VALUES ('+
                         ','.join('?' for _ in range(len(cols)+4))+')', raw_values())
        assert conn.execute("SELECT count(*) FROM billing_ledger WHERE entry_kind='posting'").fetchone()[0] == printers*days
    return folder, path, report.period, len(report.raw_counter_records)

class TimedCache(SnapshotDataCache):
    def __init__(self):
        super().__init__()
        self.measurements = []
    def read(self, key, loader, cancelled):
        def timed():
            began = perf_counter()
            value = loader()
            self.measurements.append({'component':key[1], 'seconds':perf_counter()-began,
                                      'count':len(value) if hasattr(value,'__len__') else None})
            return value
        return super().read(key, timed, cancelled)

def verify(snapshot, users, printers, days):
    rows = snapshot.data['prepared_models']['users']
    assert len(rows)==users and len(snapshot.data['subjects'])==users*printers
    assert not snapshot.data['raw_counter_records'] and not snapshot.data['prepared_models']['public_users']
    assert sum(row['usage'] for row in rows)==users*printers*days*8
    for row in rows:
        assert row['usage']==printers*days*8 and row['print']==row['copy']==printers*days*4
        for slot in row['by_slot'].values():
            assert slot['total']==days*8
            assert slot['cost_available'] and slot['cost']==days*16, slot
    assert sum(r.total for r in snapshot.data['daily_records'])==users*printers*days*8
    return {'snapshot_sha256':canonical_hash(snapshot)['sha256'],
            'models_sha256':canonical_hash(snapshot.data['prepared_models'])['sha256']}

def render(snapshot, users, printers, days, serial):
    began = perf_counter()
    widget = CloudReportsWidget(staged=True)
    widget.resize(1280,900)
    widget.tabs.setCurrentIndex(1)
    widget.show()
    app.processEvents()
    constructed = perf_counter()-began
    began = perf_counter()
    widget.set_data(**snapshot.data, tab_index=1, snapshot_token=('synthetic',serial))
    deadline = began+15
    while widget._pending_render_tail is not None and perf_counter()<deadline:
        app.processEvents()
    assert widget._pending_render_tail is None
    elapsed = perf_counter()-began
    table = widget.users_table
    texts = tuple(tuple(table.item(row,column).text() for column in range(table.columnCount()))
                  for row in range(table.rowCount()))
    assert len(texts)==users, (len(texts), users)
    assert {row[0] for row in texts} == {f'User {number:03d}' for number in range(users)}
    assert all(row[-2]==f'{days*8*printers:,.0f}' and row[-1]==f'{days*16*printers:,.2f}' for row in texts), texts[:1]
    columns = table.columnCount()
    cells = tuple(tuple((table.item(row,column).text(), table.item(row,column).toolTip(),
                         table.item(row,column).data(Qt.ItemDataRole.UserRole))
                        for column in range(table.columnCount())) for row in range(table.rowCount()))
    headers = tuple(tuple((table.groupedHeaderItem(row,column).text()
                           if table.groupedHeaderItem(row,column) is not None else None,
                           table.groupedHeaderSpan(row,column)) for column in range(table.columnCount()))
                    for row in range(table._group_left.rowCount()))
    hashed = canonical_hash({'cells':cells,'headers':headers,'mode':widget._user_table_mode})['sha256']
    widget.close()
    widget.deleteLater()
    app.processEvents()
    return {'construct_seconds':constructed,'render_seconds':elapsed,'table_sha256':hashed,'columns':columns}

result={'synthetic':True,'complete':False,'source_head':head,'platform':sys.platform,
        'comparison_ref':args.compare_ref,'baseline_source_sha256':hashlib.sha256(baseline_source).hexdigest(),
        'current_source_sha256':source_sha256,'runs_per_mode':args.runs,'workloads':[],
        'blocked_operations':blocked,'scope':'Real readers/model/staged Users table; synchronous snapshot timing excludes worker dispatch; OS/module caches warm'}
args.output.parent.mkdir(parents=True, exist_ok=True)
try:
    for users,printers,days in workloads:
        began=perf_counter()
        folder,path,period,raw_count=seed(users,printers,days)
        entry={'users':users,'printers':printers,'days':days,'raw_rows':raw_count,
               'expected_pages':users*printers*days*8,'seed_seconds':perf_counter()-began,'modes':{}}
        print(json.dumps({'seeded':{key:value for key,value in entry.items() if key!='modes'}}), flush=True)
        def load(shared):
            return load_report_snapshot(1,period,cache=DailyCacheStore(folder/'daily'),
                subject_cache=SubjectDailyCacheStore(folder/'subjects'),repository=DeviceConfigRepository(),
                shared=shared,cancelled=Event(),database_path=path)
        # Warm imports/interpreter paths for both variants before timed runs.
        # Cold samples still clear the day projections before each request.
        for version in versions:
            report_models.build_subject_name_index=versions[version]
            verify(load(TimedCache()),users,printers,days)
        snapshots={}
        for mode in ('cold_projection','warm_projection'):
            runs={version:[] for version in versions}
            for number in range(args.runs):
                order=list(versions) if number%2==0 else list(reversed(versions))
                for version in order:
                    report_models.build_subject_name_index=versions[version]
                    if mode=='cold_projection': DAY_PROJECTIONS.clear()
                    shared=TimedCache()
                    gc.collect()
                    began=perf_counter()
                    snapshot=load(shared)
                    elapsed=perf_counter()-began
                    fingerprints=verify(snapshot,users,printers,days)
                    runs[version].append({'seconds':elapsed,'components':shared.measurements,**fingerprints})
                    snapshots[version]=snapshot
            for key in ('snapshot_sha256','models_sha256'):
                assert len({run[key] for items in runs.values() for run in items})==1, key
            entry['modes'][mode]={'median_seconds':{version:statistics.median(item['seconds'] for item in items)
                                                   for version,items in runs.items()},'runs':runs}
            print(json.dumps({'users':users,'printers':printers,'days':days,'mode':mode,
                              'medians':entry['modes'][mode]['median_seconds']}),flush=True)
        ui={version:[] for version in versions}
        for number in range(args.runs):
            order=list(versions) if number%2==0 else list(reversed(versions))
            for version in order:
                ui[version].append(render(snapshots[version],users,printers,days,(number,version)))
        assert len({run['table_sha256'] for items in ui.values() for run in items})==1
        entry['ui']={'median_construct_seconds':{version:statistics.median(item['construct_seconds'] for item in items)
                                                 for version,items in ui.items()},
                     'median_render_seconds':{version:statistics.median(item['render_seconds'] for item in items)
                                              for version,items in ui.items()},'runs':ui}
        result['workloads'].append(entry)
        args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    result['complete']=True
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'complete':True,'output':str(args.output)}),flush=True)
finally:
    report_models.build_subject_name_index=versions['current']
    temporary.cleanup()
