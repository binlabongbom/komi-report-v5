"""สองเครื่องใช้วารสารเดียวกัน ต่างกันเฉพาะหลักฐานยืนยันและการรับซ้ำ"""
import base64
import copy
import json
import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_billing_web_amendment import event
from test_peer_delivery import endpoint as data_endpoint
from test_peer_https import certificates as certificates
from test_peer_https import client, server

import database
from services import group_meter_receipts as receipts
from services.daily_cache import DailyCacheStore
from services.device_config import DeviceConfig, DeviceConfigRepository
from services.monthly_history import load_usage_history
from services.peer_billing_amendments import PeerBillingAmendments
from services.peer_delivery import PeerSyncSession
from services.pricing import PriceList, PricingRepository
from services.shared_billing import SharedBillingService, capture_shared_meter_charge
from services.slot_epoch_store import SlotEpochStore

DAY = date(2026, 9, 21)


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def endpoint(path, member):
    return PeerBillingAmendments(path=path, authorize=lambda who, doc: who == member)


def connect(path):
    return sqlite3.connect(path)


def usage(path):
    with database.report_read_database(path):
        record, = load_usage_history([0], granularity="daily", today=DAY)
        return record.total, record.net_cost, record.provisional_total


@pytest.fixture
def pair(tmp_path, request):
    a = database.get_db_path()
    b = tmp_path / "peer" / "test.db"
    b.parent.mkdir(exist_ok=True)
    DeviceConfigRepository().replace_all([DeviceConfig(0, "Office", "192.0.2.10", serial="SER-1")])
    database.set_cfg("waste_paper_pct", "0")
    PricingRepository().set_prices(0, DAY, PriceList(a4_color=2))
    first = event(21, 500)
    store = SlotEpochStore()
    epoch = store.confirm(store.preview(0, first["id"], operation="initial", actor="A", reason="review"))
    last = event(21, 505, epoch, hour=12)
    signer = Ed25519PrivateKey.generate()
    identity = SimpleNamespace(installation_id="A", sign=lambda data: encode(signer.sign(data)))
    with database._open() as conn:
        group = {"local_installation_id": "A", "group_id": "a" * 64}
        conn.execute("INSERT INTO lan_peer_group VALUES(1,?)", (json.dumps(group),))
        for name, origin in [("A", first["payload"]["origin"]), ("B", "peer-origin")]:
            contact = dict(group_id=group["group_id"], member_id=name, origin=origin,
                           public_key=encode(signer.public_key().public_bytes_raw()))
            conn.execute("INSERT INTO lan_peer_members VALUES(?,?,?,?,0)",
                         (name, origin, name, json.dumps({"document": contact})))
        state = dict(device_slot=0, record_date=DAY.isoformat(), slot_epoch=epoch,
                     opening={}, latest={}, source={}, delta={}, sample_count=2,
                     device_identity={"serial": "SER-1"}, last_success=last["payload"]["observed_at"])
        state["recorded_meter_charge"] = capture_shared_meter_charge(conn, 0, DAY, state)
        assert state["recorded_meter_charge"]["net_cents"] == 1000
    with connect(a) as src, connect(b) as dst:
        src.backup(dst)
        group["local_installation_id"] = "B"
        dst.execute("UPDATE lan_peer_group SET document=?", (json.dumps(group),))
        dst.execute("UPDATE web_observation_state SET value='peer-origin' WHERE key='origin'")
    cache = DailyCacheStore().path(0, DAY)
    cache.parent.mkdir(exist_ok=True, parents=True)
    cache.write_text(json.dumps(state), encoding="utf8")
    sender, receiver = endpoint(a, "B"), endpoint(b, "A")
    publisher = receipts.ReceiptPublisher(sender.service, identity)
    with database._open(commit=False) as conn:
        local = receipts._derive(conn, 0, DAY, "SER-1")
        assert local and local[1] == state["recorded_meter_charge"]
    doc = None
    if getattr(request, "param", True):
        publisher.collect(lambda: None)
        doc = sender.pending("B")
        assert doc
    return SimpleNamespace(a=a, b=b, sender=sender, receiver=receiver, publisher=publisher,
                           cache=cache, doc=doc, epoch=epoch, identity=identity)


def test_reconnect_restores_signed_receipt_without_copying_cache_or_posting(pair):
    p = pair
    assert usage(p.a) == (5, 10, 0)
    assert usage(p.b) == (0, 0, 5)
    assert not (p.b.parent / "runtime-cache").exists()
    link = SimpleNamespace(amendment=lambda doc: p.receiver.receive("A", doc),
                           amendment_contains=lambda doc: p.receiver.contains("A", doc))
    assert p.sender.deliver_one("B", link)
    assert p.receiver.receive("A", p.doc)["committed"]
    assert p.sender.pending("B") is None
    p.cache.unlink()
    assert usage(p.a) == usage(p.b) == (5, 10, 0)
    with connect(p.b) as conn:
        assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM peer_billing_amendments").fetchone() == (1,)
        conn.execute("DELETE FROM peer_billing_deliveries")
        conn.execute("DELETE FROM peer_billing_amendments")
    assert usage(p.b) == (0, 0, 5)
    p.sender.recheck("B", link)
    assert p.sender.deliver_one("B", link)
    assert usage(p.b) == (5, 10, 0)


@pytest.mark.parametrize("fault", ["signature", "slot", "group", "event", "day", "charge", "serial", "epoch", "proof"])
def test_unknown_or_forged_receipt_cannot_promote_usage(pair, fault):
    p = pair
    doc = copy.deepcopy(p.doc)
    if fault == "signature":
        doc["signature"] = encode(bytes(64))
    else:
        payload = doc["payload"]
        payload[fault] = {"day": "2026-09-22", "slot": 1}.get(fault, "0" * 64)
        doc["id"] = receipts._digest(payload)
        doc["signature"] = p.identity.sign(receipts._json(payload).encode())
    with pytest.raises(ValueError):
        p.receiver.receive("A", doc)
    with pytest.raises(PermissionError):
        p.receiver.receive("outsider", p.doc)
    assert usage(p.b) == (0, 0, 5)


@pytest.mark.parametrize("keep_file", [True, False])
def test_later_evidence_invalidates_old_receipt_even_if_quantity_is_unchanged(pair, keep_file):
    p = pair
    p.receiver.receive("A", p.doc)
    if not keep_file:
        p.cache.unlink()
    event(21, 505, p.epoch, hour=13)
    assert usage(p.a) == (0, 0, 5)


def test_prior_ledger_takes_precedence_and_never_posts_twice(pair):
    p = pair
    service = SharedBillingService(today=lambda: date(2026, 9, 22))
    review = service.preview(0, DAY, DAY)
    ids = service.confirm(review, actor="operator", reason="test")
    assert len(ids) == 1
    assert usage(p.a) == (5, 10, 0)
    assert service.confirm(review, actor="operator", reason="test") == ids
    with connect(p.a) as c:
        assert c.execute("SELECT count(*) FROM billing_ledger").fetchone() == (1,)


def test_conflicting_local_rate_cannot_be_overwritten_by_peer(pair):
    p = pair
    with connect(p.b) as conn:
        conn.execute("UPDATE price_history SET a4_color=7")
    with pytest.raises(ValueError):
        p.receiver.receive("A", p.doc)
    assert usage(p.b) == (0, 0, 5)


def test_corrupted_result_is_not_a_receipt(pair):
    p = pair
    p.receiver.receive("A", p.doc)
    with connect(p.b) as conn:
        conn.execute("UPDATE peer_billing_amendments SET results_json='[]'")
    assert not p.receiver.contains("A", p.doc)["present"]
    assert usage(p.b) == (0, 0, 5)


@pytest.mark.parametrize("pair", [False], indirect=True)
def test_normal_startup_and_reinstall_recover_via_authenticated_session(pair, request):
    p = pair
    certs = request.getfixturevalue("certificates")
    assert p.sender.pending("B") is None
    with server(certs, data_endpoint(p.b)) as url:
        sync = PeerSyncSession(member="B", path=p.a, transport=client(certs, url),
            authorize_session=lambda who: who == "B", authorize_event=lambda *args: True,
            authorize_settings=lambda *args: True, authorize_epoch=lambda *args: True,
            authorize_amendment=lambda who, doc: who == "B", receipt_signer=p.identity)
        result = sync.run()
        assert result.status == "complete", result
        assert usage(p.b) == (5, 10, 0)
        assert sync.run().sent == 0
        p.cache.unlink()
        with connect(p.b) as conn:
            conn.execute("DELETE FROM peer_billing_deliveries")
            conn.execute("DELETE FROM peer_billing_amendments")
        sync.reconnected()
        assert sync.run().status == "complete"
        assert usage(p.a) == usage(p.b) == (5, 10, 0)


@pytest.mark.parametrize("pair", [False], indirect=True)
@pytest.mark.parametrize("fault", ["missing", "stale", "changed", "unknown", "no_price"])
def test_no_signature_can_be_invented_from_journal_alone(pair, fault):
    p = pair
    if fault == "missing":
        p.cache.unlink()
    else:
        state = json.loads(p.cache.read_bytes())
        if fault == "stale":
            state["last_success"] = "2026-09-21T10:00:00+00:00"
        if fault == "changed":
            state["recorded_meter_charge"]["net_cents"] += 1
        if fault == "unknown":
            state["slot_epoch"] = "wrong"
        if fault == "no_price":
            state.pop("recorded_meter_charge")
        p.cache.write_text(json.dumps(state), encoding="utf8")
    p.publisher.collect(lambda: None)
    assert p.sender.pending("B") is None
    assert usage(p.b) == (0, 0, 5)
    assert usage(p.a) == (0, 0, 5)


@pytest.mark.parametrize("fault", ["deleted", "missing_origin", "changed_payload", "ambiguous_origin"])
def test_journal_and_signer_must_still_match(pair, fault):
    p = pair
    key = p.doc["payload"]["event"]
    with connect(p.b) as conn:
        if fault == "deleted":
            conn.execute("DELETE FROM slot_meter_assignments WHERE event_id=?", (key,))
        elif fault == "missing_origin":
            conn.execute("DELETE FROM lan_peer_members WHERE member_id='A'")
        elif fault == "changed_payload":
            conn.execute("""UPDATE web_observations SET document_json=json_set(
                document_json,'$.payload.printer_name','other') WHERE event_id=?""", (key,))
        else:
            conn.execute("""UPDATE lan_peer_members SET document=json_set(document,
                '$.document.public_key',?) WHERE member_id='A'""", (encode(bytes(32)),))
    with pytest.raises(ValueError):
        p.receiver.receive("A", p.doc)
    with connect(p.b) as conn:
        assert conn.execute("SELECT count(*) FROM peer_billing_amendments").fetchone() == (0,)


def test_ledger_created_before_receipt_prevents_second_posting(pair):
    p = pair
    with connect(p.a) as conn:
        conn.execute("DELETE FROM peer_billing_amendments")
    service = SharedBillingService(today=lambda: date(2026, 9, 22))
    review = service.preview(0, DAY, DAY)
    service.confirm(review, actor="operator", reason="already posted")
    with pytest.raises(ValueError):
        p.sender.receive("B", p.doc)
    with connect(p.a) as conn:
        assert conn.execute("SELECT count(*),sum(net_cents) FROM billing_ledger").fetchone() == (1, 1000)
    assert usage(p.a) == (5, 10, 0)


def test_retry_of_old_receipt_cannot_starve_a_fresh_one(pair):
    p = pair
    p.sender.failed("B", p.doc["id"], code="conflict")
    event(21, 506, p.epoch, hour=13)
    state = json.loads(p.cache.read_bytes())
    with database._open() as conn:
        charge = capture_shared_meter_charge(conn, 0, DAY, state)
        state.update(recorded_meter_charge=charge, last_success=charge["observed_at"])
        assert receipts.issue(conn, p.identity, 0, DAY, state)
    fresh = p.sender.pending("B", reconnect=True)
    assert fresh and fresh["id"] != p.doc["id"]
    p.sender.acknowledge("B", {"amendment_id": fresh["id"], "committed": True})
    assert p.sender.pending("B", reconnect=True) is None
    assert usage(p.a) == (6, 12, 0)


def test_restored_reader_can_recover_from_receiver_without_original_cache(pair):
    p = pair
    p.receiver.receive("A", p.doc)
    p.cache.unlink()
    with connect(p.a) as conn:
        conn.execute("DELETE FROM peer_billing_amendments")
    assert usage(p.a) == (0, 0, 5)
    link = SimpleNamespace(amendment=lambda doc: p.sender.receive("B", doc),
                           amendment_contains=lambda doc: p.sender.contains("B", doc))
    p.receiver.recheck("A", link)
    assert p.receiver.deliver_one("A", link)
    assert usage(p.a) == usage(p.b) == (5, 10, 0)
    with connect(p.a) as conn:
        original = conn.execute("SELECT document_json FROM peer_billing_amendments").fetchone()[0]
        assert json.loads(original) == p.doc
        assert conn.execute("SELECT count(*) FROM billing_ledger").fetchone() == (0,)


def test_conflicting_cache_keeps_review_until_evidence_agrees(pair):
    p = pair
    state = json.loads(p.cache.read_bytes())
    state["recorded_meter_charge"]["net_cents"] += 1
    p.cache.write_text(json.dumps(state), encoding="utf8")
    assert usage(p.a) == (0, 0, 5)
    p.cache.unlink()
    assert usage(p.a) == (5, 10, 0)
