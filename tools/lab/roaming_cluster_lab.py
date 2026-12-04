"""Run a temporary roaming coordinator and two synthetic collectors in separate processes."""
from contextlib import ExitStack
import json
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from roaming_authority import canonical, initialize, serve


# Canonical components mirror the fields bound by ReadScope.document().
SCOPE = json.dumps({"company_id": "lab", "serial": "synthetic", "slot": 0,
                    "settings_revision": "fixture", "epoch_id": "fixture-epoch"}, sort_keys=True, separators=(",", ":"))


def channel(ctx):
    # Anonymous one-way OS pipes work on hosts that forbid socket listeners.
    first_reader, second_writer = ctx.Pipe(duplex=False)
    second_reader, first_writer = ctx.Pipe(duplex=False)
    return (first_reader, first_writer), (second_reader, second_writer)


def receive(pair):
    if not pair[0].poll(10):
        raise TimeoutError("lab peer response timed out")
    return json.loads(pair[0].recv_bytes())


def exchange(pair, command):
    pair[1].send_bytes(canonical(command))
    return receive(pair)


def close(pair):
    for conn in pair:
        conn.close()


def collector(control, upstream):
    """A local driver simulates a meter result and controls delivery/ACK loss."""
    try:
        while True:
            command = json.loads(control[0].recv_bytes())
            if command.get("fault") == "partition":
                close(upstream)
                reply = {"disconnected": True}
            else:
                try:
                    reply = exchange(upstream, command["request"])
                    if command.get("fault") == "lose_ack":
                        reply = {"error": "Unavailable"}
                except (EOFError, OSError, TimeoutError):
                    reply = {"error": "Unavailable"}
            control[1].send_bytes(canonical(reply))
    except (EOFError, OSError):
        pass
    finally:
        close(control)
        close(upstream)


def stop(process):
    if process.is_alive():
        process.terminate()
    process.join(5)
    if process.is_alive():
        process.kill()
        process.join(5)
    if process.is_alive():
        raise RuntimeError("lab process did not stop")


class Cluster(ExitStack):
    def __init__(self, directory, roster):
        super().__init__()
        ctx = get_context("spawn")
        self.control, authority_control = channel(ctx)
        self.callback(close, self.control)
        self.peers, self.workers = {}, {}
        # Each trusted session is fixed at provisioning. A reconnect session
        # can use the same member name, but cannot impersonate another member.
        sessions = [(session, member, *channel(ctx)) for session, member in roster]
        self.authority = ctx.Process(target=serve, args=(
            directory, authority_control, [(member, server) for _, member, _, server in sessions], SCOPE))
        try:
            self.authority.start()
            self.callback(stop, self.authority)
            close(authority_control)
            for _, _, _, server in sessions:
                close(server)
            if receive(self.control) != {"ready": True}:
                raise RuntimeError("authority failed to start")
            for session, _, client, _ in sessions:
                parent, child = channel(ctx)
                self.callback(close, parent)
                worker = ctx.Process(target=collector, args=(child, client))
                worker.start()
                self.callback(stop, worker)
                self.peers[session], self.workers[session] = parent, worker
                close(child)
        except BaseException:
            self.close()
            raise
        finally:
            close(authority_control)
            for _, _, client, server in sessions:
                close(client)
                close(server)

    def admin(self, op, **fields):
        return exchange(self.control, {"op": op, **fields})["result"]

    def request(self, session, op, *, fault=None, **fields):
        return exchange(self.peers[session], {"request": {"op": op, **fields}, "fault": fault})


def check(condition, label):
    if not condition:
        raise RuntimeError(label)


def exercise(directory, first, second):
    initialize(directory)
    with Cluster(directory, [(first, first), (second, second), ("reconnected", first)]) as cluster:
        # Last poll was before midnight; a missed poll resumes on the next
        # day with the actual sample time supplied by the replacement.
        early, late, last = ("2030-01-01T23:50:00+00:00", "2030-01-02T00:10:00+00:00",
                             "2030-01-02T00:20:00+00:00")
        # Pre-enrol the same work IDs that subsequent polling and retries use.
        for key in ("poll-001", "poll-002", "poll-003"):
            cluster.admin("schedule", scope=SCOPE, id=key)
        # Warm up each spawned collector before starting the time-bounded lease.
        for session in cluster.peers:
            check(cluster.request(session, "acquire", scope="invalid", ttl=1) ==
                  {"error": "PermissionError"}, "unauthorized scope")
        # Two independent workers contend before either caller observes the
        # response. Whichever gets the short grant must yield on expiration.
        for session in (first, second):
            cluster.peers[session][1].send_bytes(canonical(
                {"request": {"op": "acquire", "scope": SCOPE, "ttl": 1}}))
        outcomes = [receive(cluster.peers[session]) for session in (first, second)]
        check(sum("result" in item for item in outcomes) == 1 and {"error": "Fenced"} in outcomes,
              "concurrent worker acquisition granted overlapping leases")
        deadline = monotonic() + 8
        while True:
            result = cluster.request(first, "acquire", scope=SCOPE, ttl=1.5)
            if "result" in result:
                break
            check(result == {"error": "Fenced"} and monotonic() < deadline, "first grant timed out")
            sleep(0.05)
        old = result["result"]
        check(cluster.request(second, "acquire", scope=SCOPE, ttl=30) == {"error": "Fenced"}, "double grant")
        one = cluster.request(first, "commit", lease=old, id="poll-001", total=100, observed_at=early)["result"]
        check(cluster.request(first, "next", lease=old)["result"] == "poll-002", "missing pending observation")
        check(exchange(cluster.peers[first], {"fault": "partition"}) == {"disconnected": True}, "partition")
        check(cluster.request(first, "commit", lease=old, id="poll-002", total=105, observed_at=early) ==
              {"error": "Unavailable"}, "disconnected collector accepted a write")
        check(cluster.admin("inspect")["work"][SCOPE]["poll-002"] is None, "unsubmitted draft entered ledger")
        stop(cluster.workers[first])

        deadline = monotonic() + 8
        while True:
            reply = cluster.request(second, "acquire", scope=SCOPE, ttl=30)
            if "result" in reply:
                break
            check(reply == {"error": "Fenced"} and monotonic() < deadline, "takeover timed out")
            sleep(0.05)
        new = reply["result"]
        check(new["sequence"] > old["sequence"], "stale fencing token")
        check(cluster.request(second, "next", lease=new)["result"] == "poll-002", "pending work lost")
        for op, args in (("renew", {"ttl": 30}), ("commit", {"id": "poll-002", "total": 105, "observed_at": early})):
            check(cluster.request("reconnected", op, lease=old, **args) == {"error": "Fenced"}, "old writer")
        check(cluster.request(second, "commit", lease=new, id="poll-001", total=100, observed_at=early)["result"] == one,
              "duplicate retry changed writer or value")
        check(cluster.request(second, "commit", lease=new, id="poll-001", total=101, observed_at=early) == {"error": "Fenced"},
              "conflicting sample accepted")
        # Discard the successful response at the transport boundary. Kill the
        # authority without normal shutdown before the client retries.
        check(cluster.request(second, "commit", lease=new, id="poll-002", total=110, observed_at=late, fault="lose_ack")
              == {"error": "Unavailable"}, "ACK loss")
        stop(cluster.authority)
        check(cluster.request(second, "commit", lease=new, id="poll-003", total=130, observed_at=last) ==
              {"error": "Unavailable"}, "owner wrote during authority outage")

    with Cluster(directory, [(first, first), (second, second)]) as recovered:
        # A previously scheduled tick can also be re-submitted after a restart.
        recovered.admin("schedule", scope=SCOPE, id="poll-002")
        lease = recovered.request(first, "acquire", scope=SCOPE, ttl=30)["result"]
        check(lease["term"] > new["term"], "authority term did not advance")
        check(recovered.request(second, "commit", lease=new, id="poll-003", total=120, observed_at=late) ==
              {"error": "Fenced"}, "precrash lease accepted")
        two = recovered.request(first, "commit", lease=lease, id="poll-002", total=110, observed_at=late)["result"]
        check(two == [new["term"], new["sequence"], second, 110, late], "lost ACK created a duplicate")
        check(recovered.request(first, "next", lease=lease)["result"] == "poll-003", "crash lost pending work")
        recovered.request(first, "commit", lease=lease, id="poll-003", total=130, observed_at=last)["result"]
        check(recovered.request(first, "next", lease=lease)["result"] is None, "unexpected pending work")
        rows = recovered.admin("inspect")["work"][SCOPE]
        check(list(sorted(rows)) == ["poll-001", "poll-002", "poll-003"] and
              [rows[key][2:] for key in sorted(rows)] == [[first, 100, early], [second, 110, late], [first, 130, last]],
              "accepted samples or attribution changed")
        return {"initial_writer": first, "takeover_writer": second, "committed_observations": len(rows),
                "first_total": rows["poll-001"][3], "last_total": rows["poll-003"][3]}


def main():
    with TemporaryDirectory(prefix="komi-fencing-lab-") as directory:
        cases = [exercise(Path(directory) / first, first, second)
                 for first, second in (("primary", "standby"), ("standby", "primary"))]
    print(json.dumps({"passed": True, "synthetic": True, "cases": cases}))


if __name__ == "__main__":
    main()
