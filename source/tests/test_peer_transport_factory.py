import pytest

from services.peer_network import PeerNetworkNode
from services.peer_transport_factory import PeerTransportFactory
from test_peer_membership import member


def test_production_tls_factory_uses_individual_pinned_leaf_certificates(tmp_path):
    a, b = member(tmp_path, 'A'), member(tmp_path, 'B')
    a.initialize_primary('Synthetic company')
    b.accept_invitation(a.invitation(), company='Synthetic company', primary_id='A')
    peers = {'A': a, 'B': b}
    factories = {name: PeerTransportFactory(peer, runtime_root=tmp_path / 'runtime',
        hostname='fixture-' + name.lower(), lan_ips=['127.0.0.1']) for name, peer in peers.items()}
    nodes = {name: PeerNetworkNode(access=peer, client_for=factories[name].client, ready=lambda slot: False)
             for name, peer in peers.items()}
    contexts = {name: factories[name].context(server=True) for name in nodes}
    try:
        for name, node in nodes.items():
            address = node.start(('127.0.0.1', 0), context=contexts[name])
            packet = factories[name].own_contact(host='127.0.0.1', port=address[1])
            for peer in peers.values():
                peer.accept_contact(packet)
        for name, factory in factories.items():
            factory.refresh_server_trust(contexts[name])
        # No fixture CA, permissive certificate resolver or OS trust change.
        result = factories['A'].client('B').manifest()
        assert result['through'] == 0
        assert nodes['A'].session('B').run().status == 'complete'
    finally:
        for node in nodes.values():
            node.stop(wait=True)


def test_legacy_contact_requires_exact_pin_then_renews_from_signed_peer(tmp_path, monkeypatch):
    from services import peer_transport_factory

    a, b = member(tmp_path, 'A'), member(tmp_path, 'B')
    a.initialize_primary('Synthetic company')
    b.accept_invitation(a.invitation(), company='Synthetic company', primary_id='A')
    host = '127.0.0.1'
    factories = {peer.member_id: PeerTransportFactory(peer, runtime_root=tmp_path, lan_ips=[host])
                 for peer in (a, b)}
    for factory in factories.values():
        packet = factory.own_contact(host=host, port=37853)
        a.accept_contact(packet)
        b.accept_contact(packet)
    old = a.contacts()
    nodes = {peer.member_id: PeerNetworkNode(access=peer, client_for=factories[peer.member_id].client,
             ready=lambda slot: False) for peer in (a, b)}
    try:
        # Use ephemeral loopback listeners, with no UDP discovery or real LAN.
        ports = {name: node.start((host, 0), context=factories[name].context(server=True))[1]
                 for name, node in nodes.items()}
        renewed = factories['B'].own_contact(host=host, port=ports['B'])
        b.accept_contact(renewed)
        # Another trusted group certificate on the new port is insufficient.
        monkeypatch.setattr(peer_transport_factory, 'PEER_PORT', ports['A'])
        with pytest.raises(PermissionError, match='certificate'):
            factories['A'].client('B').manifest()
        assert a.contacts() == old
        monkeypatch.setattr(peer_transport_factory, 'PEER_PORT', ports['B'])
        assert nodes['A'].session('B').run().status == 'complete'
        assert renewed in a.contacts()
        # Newer signed custom addresses continue to take precedence.
        monkeypatch.setattr(peer_transport_factory, 'PEER_PORT', ports['A'])
        assert factories['A'].client('B').port == ports['B']
    finally:
        for node in nodes.values():
            node.stop(wait=True)
