"""Capture and replay existing KOMI Web observation envelopes for the lab."""
import hashlib
import json

from services.reader_jobs import ReadScope
from services.web_observations import _json, validate_event


def web_event(scope_document, target, writer, key, reading):
    scope = ReadScope(**json.loads(scope_document))
    if scope.document() != scope_document or reading["host"] != target["host"] or writer not in target["origins"]:
        raise PermissionError("reading target or writer origin changed")
    # A poll ID is scoped, but the destination's origin/read ID uniqueness
    # also covers other devices/epochs. Include the complete scope in its ID.
    read_id = hashlib.sha256(_json([scope_document, key]).encode()).hexdigest()
    payload = {"format": "komi.web.observation.v2", "meter_epoch_id": scope.epoch_id,
               "origin": target["origins"][writer], "read_id": read_id, "slot": scope.slot,
               "serial": scope.serial, "printer_name": target["printer_name"],
               "observed_at": reading["collected_at"], "reading": reading}
    event = {"id": hashlib.sha256(_json(payload).encode()).hexdigest(), "payload": payload}
    validate_event(event)
    return event


def replay(client, scope, store):
    """Rebuild an independent local observation projection, safely repeatable."""
    from roaming_mtls import poll

    offset = 0
    while True:
        event = poll(client, "page", scope=scope.document(), after=offset)["event"]
        if event is None:
            return offset
        # The existing receiver verifies the content hash and epoch, inserts
        # idempotently, and updates existing per-epoch maxima atomically.
        store.receive([event], expected_slot=scope.slot, expected_serial=scope.serial, expected_epoch=scope.epoch_id)
        offset += 1
