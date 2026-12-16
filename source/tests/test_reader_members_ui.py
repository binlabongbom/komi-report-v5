from types import SimpleNamespace as NS

from services.reader_status import member_rows, newest_time


def test_member_roles_change_without_probing_and_connection_is_not_data(monkeypatch):
    from services import reader_status
    monkeypatch.setattr(reader_status, 'local_computer_name', lambda: 'QA-DESK')
    monkeypatch.setattr(reader_status, 'latest_local_data', lambda p: '2026-09-23T09:00:00+07:00')
    owners = {0: 'LOCAL', 1: 'REMOTE'}
    states = [{'member': 'REMOTE', 'error': '', 'status': 'idle', 'last_success': '2026-09-23T09:10:00+07:00'}]
    def forbidden(*a, **kw):
        raise AssertionError('Display must not start a probe or elect a reader')
    election = NS(owner=lambda scope: owners[scope], partial=lambda slot: False,
                  select=forbidden, probe=forbidden)
    polling = NS(repository=NS(list=lambda **kw: [NS(slot=0,name='Office'), NS(slot=1,name='Sales')]),
        peer_network=NS(member_id='LOCAL',access=NS(members=lambda slot: ['LOCAL','REMOTE'])),
        peer_history=NS(snapshot=lambda: states),
        peer_network_runtime=NS(state='connected'),
        shared_reads=NS(router=NS(election=election),current_scope=lambda slot:slot,snapshot=lambda: []))
    evidence={'REMOTE':dict(name='QA-OTHER',data_at='2026-09-23T08:00:00+07:00',connected_at='')}
    rows=member_rows(polling,evidence)
    assert rows[0]['name']=='QA-DESK · คอมนี้'
    assert rows[0]['role']=='ผู้อ่านหลัก / ผู้รับข้อมูล'
    assert 'จาก QA-OTHER' in rows[0]['details']
    assert rows[1]['connected_at']=='2026-09-23T09:10:00+07:00'
    assert rows[1]['data_at']=='2026-09-23T08:00:00+07:00'
    owners[1]='LOCAL'
    rows=member_rows(polling,evidence)
    assert rows[0]['role']=='ผู้อ่านหลัก'
    assert rows[1]['role']=='ผู้รับข้อมูล'
    states[0]['error']='unreachable'
    assert member_rows(polling,evidence)[1]['role']=='รอตรวจสอบบทบาท'


def test_latest_time_uses_timestamp_not_connection_or_text_order():
    assert newest_time(['invalid',None,'2026-09-23T10:00:00+07:00','2026-09-23T04:00:00+00:00'])=='2026-09-23T04:00:00+00:00'
    assert newest_time([None,'invalid'])==''


def test_member_rows_use_installation_identity_while_network_is_detached(tmp_path, monkeypatch):
    from test_computer_names import contact, insert

    import database
    from services import reader_status

    monkeypatch.setattr(reader_status, 'local_computer_name', lambda: 'QA-DESK')
    monkeypatch.setattr(reader_status, 'latest_local_data', lambda polling: '')
    polling = NS(repository=NS(list=lambda **kw: [NS(slot=0, name='Office')]),
                 peer_network=None, shared_reads=None, peer_network_runtime=NS(state='not_enrolled'),
                 peer_history=NS(snapshot=lambda: []))
    assert member_rows(polling, {})[0]['role'] == 'ผู้อ่านหลัก'
    local = contact(tmp_path, 'B', 'qa-desk', '192.0.2.10')
    other = contact(tmp_path, 'A', 'qa-desk', '192.0.2.11')
    database.set_cfg('installation_id', 'B')
    with database._open() as conn:
        insert(conn, other)
        insert(conn, local)
    evidence = reader_status.member_evidence(database.get_db_path())
    rows = member_rows(polling, evidence)
    assert [(r['member'], r['name']) for r in rows] == [
        ('B', 'QA-DESK · คอมนี้'), ('A', 'qa-desk (192.0.2.11)')]
    assert all(r['role'] == 'รอตรวจสอบบทบาท' and r['details'] == '—' for r in rows)

    polling.peer_network = NS(member_id='B', access=NS(members=lambda slot: ['A', 'B']))
    polling.peer_network_runtime.state = 'connected'
    polling.shared_reads = NS(router=NS(election=NS(owner=lambda scope: 'A', partial=lambda slot: False)),
                              current_scope=lambda slot: slot, snapshot=lambda: [])
    rows = member_rows(polling, evidence)
    assert [(r['member'], r['role']) for r in rows] == [('B', 'ผู้รับข้อมูล'), ('A', 'ผู้อ่านหลัก')]


def test_incomplete_group_check_does_not_claim_a_primary_or_unconfirmed_receivers(monkeypatch):
    monkeypatch.setattr('services.reader_status.latest_local_data', lambda polling: '')
    election = NS(owner=lambda scope: 'LOCAL', partial=lambda slot: True)
    polling = NS(repository=NS(list=lambda **kw: [NS(slot=0, name='Office')]),
                 peer_network=NS(member_id='LOCAL', access=NS(members=lambda slot: ['LOCAL', 'REMOTE'])),
                 peer_network_runtime=NS(state='connected'), peer_history=NS(snapshot=lambda: []),
                 shared_reads=NS(router=NS(election=election), current_scope=lambda slot: slot, snapshot=lambda: []))
    evidence = {'REMOTE': {'name': 'QA-OTHER'}}
    local, remote = member_rows(polling, evidence)
    assert local['role'] == 'ผู้อ่านชั่วคราว'
    assert 'ติดต่อสมาชิกไม่ครบ' in local['details']
    assert remote['role'] == 'รอตรวจสอบบทบาท' and remote['details'] == '—'
    election.partial = lambda slot: False
    assert [r['role'] for r in member_rows(polling, evidence)] == ['ผู้อ่านหลัก', 'ผู้รับข้อมูล']
