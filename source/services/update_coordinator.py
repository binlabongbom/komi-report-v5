"""Explicit apply orchestration over UpdateManager, with NO native broker.

The injected broker is a trusted in-process capability, not a path/config/IPC
message. Only synthetic brokers are supplied in this repository. Its own
protected, serialized transaction must authorize and pin the review, enforce
one-shot execution, hold service/writer admission durably across crashes and
attest database completion. Ordinary application files cannot provide that trust.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from uuid import uuid4

from services import update_service as updates


@dataclass(frozen=True)
class ApplyReview:
    receipt_sha256: str
    manifest_sha256: str
    artifact_sha256: str
    policy_sha256: str
    source_commit: str
    current_version: str
    target_version: str


@dataclass(frozen=True)
class ApplyResult:
    status: str
    receipt_sha256: str
    cached: bool = False


class ApplyCoordinator:
    """No executable/command/service name/path is accepted as an apply request.

    A future broker must resolve its OWN authenticated immutable payload from
    the review. UpdateManager's install(path, version) callback is not permission
    to execute that ordinary app path with greater privilege. Native integration
    stays absent until that boundary and installed admission runtime exist.
    """

    def __init__(self, manager, *, broker=None):
        self.manager = manager
        self.broker = broker  # No environment/preference/policy-file broker loader.

    def review(self):
        manager = self.manager
        if manager.policy is None or manager.policy.receipt is None:
            raise updates.UpdateBlocked("receipt_policy_required_for_apply")
        if manager._state().get("status") != "prepared":
            raise updates.UpdateBlocked("recovery_required")
        release = manager._prepared_release()
        manager._check_file(updates._plain_file(manager.ready / updates._filename(release)), release)

        def sha(raw):
            return hashlib.sha256(raw).hexdigest()

        return ApplyReview(sha(updates._small_file(manager.ready / "admission/admission.json")),
            sha(updates._small_file(manager.ready / "approval.json")), release["sha256"],
            updates._receipt_policy_digest(manager.policy), release["source_commit"],
            manager.current, release["version"])

    def _require_broker(self, review):
        if self.broker is None:
            raise updates.UpdateBlocked("native_coordinator_unavailable")
        if not isinstance(review, ApplyReview):
            raise updates.UpdateBlocked("invalid_apply_review")

    def _manager(self, transaction):
        manager = self.manager
        # Never leave an adapter installed on the desktop's preparation manager.
        return updates.UpdateManager(manager.database, manager.policy, current=manager.current,
            publisher_check=manager.publisher_check, clock=manager.clock, maintenance=transaction.maintenance)

    def _rehearse_restore(self):
        """An online snapshot and real restore to a NEW disposable DB, pre-stop.

        This snapshot is evidence only, never selected as the rollback snapshot.
        UpdateManager still takes its own final backup after writer admission.
        """
        root = self.manager.ready / "preflight" / uuid4().hex
        snapshot = root / "snapshot/database.sqlite3"
        trial = root / "restore/database.sqlite3"
        backup = updates.backup_database(self.manager.database, snapshot)
        result = updates.restore_database(snapshot, trial)
        after = result["after"]
        if (not result["critical_counts_match_backup"] or after["integrity"] != "ok"
                or after["user_version"] != backup["user_version"]
                or result["backup"]["sha256"] != backup["sha256"]):
            raise updates.UpdateBlocked("restore_rehearsal_failed")
        # Bind all schema/row values too; counts alone cannot prove a restore.
        snapshot_digest, restored_digest = _database_digest(snapshot), _database_digest(trial)
        if snapshot_digest != restored_digest:
            raise updates.UpdateBlocked("restore_rehearsal_failed")
        return {"snapshot_sha256": backup["sha256"], "restored_sha256": after["sha256"],
                "schema_version": backup["user_version"], "data_digest": restored_digest}

    def apply(self, review, *, confirmed=False):
        self._require_broker(review)
        if confirmed is not True:
            raise updates.UpdateBlocked("apply_confirmation_required")
        # The broker must independently authorize, pin and serialize this exact
        # review. A boolean from the desktop is not privileged authorization.
        with self.broker.claim(review, create=True) as transaction:
            if transaction.result_status is not None:
                return self._result(transaction, review, cached=True)
            if transaction.phase != "reserved":
                raise updates.UpdateBlocked("coordinator_recovery_required")
            try:
                if self.review() != review:
                    raise updates.UpdateBlocked("apply_review_changed")
                transaction.verify_rollback_source(review.current_version)
                transaction.record("preflight_started")
                proof = self._rehearse_restore()
                transaction.record("preflight_verified", proof)
                if self.review() != review:
                    raise updates.UpdateBlocked("apply_review_changed")
            except Exception:
                transaction.finish("rejected")
                return self._result(transaction, review)
            except BaseException:
                transaction.finish("rejected")
                raise
            # Record intent BEFORE the broker may stop even the first service.
            try:
                transaction.record("stopping")
                self._manager(transaction).apply()
            except Exception:
                return self._settle(transaction, review)
            except BaseException:
                transaction.record("recovery_required")
                raise
            return self._settle(transaction, review)

    def _settle(self, transaction, review):
        try:
            return self._verified_settle(transaction, review)
        except Exception:
            transaction.record("recovery_required")
            return ApplyResult("recovery_required", review.receipt_sha256)

    def _verified_settle(self, transaction, review):
        manager = self.manager
        outcome = transaction.verified_database_outcome()
        if manager.ready.exists():
            # A prepared journal and an authoritative no-installer-entry proof
            # permit only a pre-install abort. Never restore a preview backup.
            if manager._state().get("status") == "prepared" and transaction.verify_no_install():
                outcome = "aborted"
            else:
                transaction.record("recovery_required")
                return ApplyResult("recovery_required", review.receipt_sha256)
        if outcome not in {"applied", "rolled_back", "aborted"}:
            transaction.record("recovery_required")
            return ApplyResult("recovery_required", review.receipt_sha256)
        transaction.record("restart_pending", {"outcome": outcome})
        return self._resume(transaction, review)

    def recover(self, review):
        self._require_broker(review)
        with self.broker.claim(review, create=False) as transaction:
            if transaction.result_status is not None:
                return self._result(transaction, review, cached=True)
            if transaction.phase not in {"preflight_started", "preflight_verified", "stopping", "recovery_required"}:
                raise updates.UpdateBlocked("coordinator_recovery_required")
            try:
                if self.manager.ready.exists():
                    state = self.manager._state()
                    if state.get("status") == "prepared" and transaction.verify_no_install():
                        return self._settle(transaction, review)
                    # Existing recovery alone decides whether final backup,
                    # original admission and prior program are provable.
                    self._manager(transaction).recover()
                return self._settle(transaction, review)
            except Exception:
                transaction.record("recovery_required")
                return ApplyResult("recovery_required", review.receipt_sha256)

    def resume_services(self, review):
        self._require_broker(review)
        with self.broker.claim(review, create=False) as transaction:
            if transaction.result_status is not None:
                return self._result(transaction, review, cached=True)
            if transaction.phase != "restart_pending":
                raise updates.UpdateBlocked("service_resume_not_pending")
            return self._resume(transaction, review)

    def _resume(self, transaction, review):
        # No UpdateManager apply/restore call here. Once writes can resume,
        # failure to start a service must not rewind program or database.
        try:
            from services.maintenance_admission import require_writer_admission

            outcome = transaction.pending_service_outcome
            proof = transaction.verified_database_outcome()
            if (outcome not in {"applied", "rolled_back", "aborted"}
                    or (proof != outcome and not (outcome == "aborted" and transaction.verify_no_install()))):
                raise updates.UpdateBlocked("database_completion_unverified")
            require_writer_admission(self.manager.database)
        except Exception:
            transaction.record("recovery_required")
            return ApplyResult("recovery_required", review.receipt_sha256)
        expected = review.target_version if outcome == "applied" else review.current_version
        try:
            transaction.restore_services(expected)
        except Exception:
            return ApplyResult("restart_pending", review.receipt_sha256)
        transaction.finish(outcome)
        return self._result(transaction, review)

    @staticmethod
    def _result(transaction, review, *, cached=False):
        return ApplyResult(transaction.result_status, review.receipt_sha256, cached)


def _database_digest(path):
    """Streaming logical digest, with explicit SQLite value types, no row export."""
    import sqlite3
    from contextlib import closing

    digest = hashlib.sha256()
    def add(value):
        if isinstance(value, bytes):
            raw = b"blob:" + value
        else:
            raw = (type(value).__name__ + ":" + repr(value)).encode("utf-8")
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        add(conn.execute("PRAGMA user_version").fetchone()[0])
        definitions = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        for definition in definitions:
            for item in definition:
                add(item)
        for kind, name, _, _ in definitions:
            if kind == "table":
                quoted = '"' + name.replace('"', '""') + '"'
                # VACUUM/backup may change physical row order of WITHOUT ROWID
                # tables. Sort by every declared column for a stable comparison.
                columns = len(conn.execute("PRAGMA table_info(" + quoted + ")").fetchall())
                order = ",".join(str(i + 1) for i in range(columns))
                add(name)
                for row in conn.execute("SELECT * FROM " + quoted + " ORDER BY " + order):
                    add(len(row))
                    for item in row:
                        add(item)
    return digest.hexdigest()
