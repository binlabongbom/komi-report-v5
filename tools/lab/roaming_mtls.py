"""Loopback-only lab binding for a durable roaming authority.

An isolated operator provisions a coordinator CA/pin and approved member
fingerprints. No production enrolment or printer configuration is inferred.
"""
from contextlib import contextmanager
import ssl
from threading import Thread

from services.peer_https import PeerHTTPSClient, PeerHTTPSServer, tls_context
from roaming_fencing import Fenced


@contextmanager
def endpoint(authority, context, approved):
    def dispatch(member, operation, data):
        if operation != "roaming.poll" or data.get("op") not in {"acquire", "renew", "next", "publish", "page"}:
            raise PermissionError("collector operation not authorized")
        if "member" in data:
            raise PermissionError("caller identity is bound to its certificate")
        try:
            return {"accepted": authority.request(member, data)}
        except Fenced:
            return {"fenced": True}

    host = PeerHTTPSServer(("127.0.0.1", 0), context=context,
                           resolve_member=approved.get, dispatch=dispatch, timeout=3)
    thread = Thread(target=host.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"https://127.0.0.1:{host.server_port}"
    finally:
        host.shutdown()
        host.server_close()
        thread.join()
        host.wait_requests()


def connect(origin, tls, authority_pin):
    return PeerHTTPSClient(origin, member="coordinator", context=tls_context(**tls),
                           authorize_certificate=lambda member, pin: member == "coordinator" and pin == authority_pin,
                           timeout=3)


def poll(client, op, **fields):
    reply = client.call("roaming.poll", {"op": op, **fields})
    if reply == {"fenced": True}:
        raise Fenced("grant unavailable")
    if not isinstance(reply, dict) or set(reply) != {"accepted"}:
        raise ValueError("unexpected roaming response")
    return reply["accepted"]


def collect(origin, tls, authority_pin, scope, sample, stop, *, ttl=3, interval=0.1):
    """A standby independently retries acquisition; no supervisor promotes it."""
    client = connect(origin, tls, authority_pin)
    lease = None
    while not stop.is_set():
        try:
            if lease is None:
                lease = poll(client, "acquire", scope=scope, ttl=ttl)
            else:
                lease = poll(client, "renew", lease=lease, ttl=ttl)
            key = poll(client, "next", lease=lease)
            if key is not None:
                reading = sample(key)
                poll(client, "publish", lease=lease, id=key, reading=reading.to_dict())
        except (PermissionError, ssl.SSLError):
            # Certificate/member/hostname errors must not downgrade to another
            # transport or authorize local commits.
            raise
        except (ConnectionError, TimeoutError, Fenced):
            lease = None
        stop.wait(interval)
