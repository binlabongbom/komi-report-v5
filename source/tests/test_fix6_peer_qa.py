"""Exercise the pinned fix6 network implementation against the QA peer on loopback."""

import hashlib
import importlib.util
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_peer_network as peers
from test_peer_https import certificates  # noqa: F401
from test_peer_network import network  # noqa: F401

from services.update_service import UpdateBlocked

BASE = "c93db1147f1f8bf745f604f722d6bc03226c39b5"
DIGEST = "c0d1410c187d357b3782ca6fdd315eba2d40c9b19587ef9b496dacb66d8b579c"


@pytest.fixture(params=["A", "B"])
def mixed(request, tmp_path, monkeypatch):
    data = subprocess.check_output(
        ["git", "show", BASE + ":source/services/peer_network.py"], cwd=Path(__file__).parent
    )
    assert hashlib.sha256(data).hexdigest() == DIGEST
    path = tmp_path / "fix6_node.py"
    path.write_bytes(data)
    spec = importlib.util.spec_from_file_location("fix6_node", path)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    current = peers.PeerNetworkNode

    def create(**kwargs):
        cls = old.PeerNetworkNode if kwargs["access"].member_id == request.param else current
        return cls(**kwargs)

    monkeypatch.setattr(peers, "PeerNetworkNode", create)
    return request.param


def test_simultaneous_manual_web_with_fix6(mixed, network):  # noqa: F811
    peers.test_real_tls_manual_reader_and_joiner_receive_one_committed_web_result(network)
    nodes, _, _, _ = network
    assert not hasattr(nodes[mixed], "maintenance")


def test_fix6_does_not_grant_update_reservation(mixed, network):  # noqa: F811
    nodes, _, _, ready = network
    other = "A" if mixed == "B" else "B"
    old, new = nodes[mixed], nodes[other]
    ready.remove(other)
    assert old.shared_reads.scheduled_owner(0)
    ready.add(other)
    assert not new.shared_reads.scheduled_owner(0)
    now = datetime(2027, 1, 29, 10, 10, tzinfo=UTC)
    peers.collect(old, "latest", lambda: peers._reading(301, collected_at=now))
    assert old.session(other).run().status == "complete"
    new.maintenance.wall = lambda: now
    with pytest.raises(UpdateBlocked, match="waiting_for_reader"):
        new.maintenance.begin([0])
    assert not new.maintenance.departing and not new.maintenance.reserving
    assert old.shared_reads.scheduled_owner(0)
