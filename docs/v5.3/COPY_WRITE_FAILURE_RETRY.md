# Partial SQLite write failure and ordinary import retry

Baseline: `042de6ab8c9b9d92dd9d63761f56226b9a54ed76`.

Existing coverage already tested a rejected migration, cancellation, a killed
worker with owned-pending cleanup, publication/no-overwrite, and successful
inactive reports. The missing intersection was an actual interrupted SQLite
backup through the native administrator import UI, followed by an ordinary
retry at the same new destination and repeat report/Excel reads.

The new four cases reuse exact-source synthetic 5.2.4 and 5.2.12 fixtures in
Thai/English. A test-only SQLite Connection subclass copies one page using the
real backup API and raises an OperationalError in its progress callback. The
first recovery snapshot has already been retained; the second DB copy is
incomplete. No disk filling, permission mutation, executable payload, customer
data or production injection hook is used.

The backend already correctly removes the owned incomplete workspace, publishes
no destination, clears confirmation and returns no success receipt. However,
preview's bounded I/O error code made the UI say only "Copy or evidence is
unavailable. Check the copy again" even when writing the new copy failed. Four
cases reproduce the missing write-access/free-space/retry guidance before the
change. The only runtime change is a create-operation-specific presentation
code and Thai/English text: check copy read access, destination write access and
free space; resolve the issue, click Check new destination, then confirm again.
It does not claim a specific underlying cause or expose the raw SQLite error.
Review/history error classification and all backend refusals remain unchanged.

The same native dialog revalidates the same absent destination, requires fresh
confirmation, and completes the existing migration once. It cannot adopt an
incomplete directory or enable the effective DB/Collector. Two new report
widgets and two Excel exports on the completed inactive DB must each retain:

- Device/day pages: 5+3 and 7+4; users: 8 and 11; total 19.
- Decimal cost 19.00; distinct string account ID `007` preserved.
- Original history comparison before failure, after failure and after retry:
  5->5 and 3->3, both matched.
- Identical source fingerprint, original projection/DB bytes and effective DB;
  identical completed target fingerprint after repeat reads/exports.

The focused validation includes 167 import/history/Excel UI/preview cases and
63 existing staging/recovery/process-death cases (230 total). CI is validation
only, exact revision, locked dependencies and text-only synthetic artifacts.
The integration inventory increases by four cases, without another fixture
generator. Final CI counts and source SHA belong to the handoff evidence.

No backend, migration definition, schema35, default, trust, activation, native
installer or update change. Source-fixture coverage is not installed-version
provenance, physical disk-failure/power-loss proof or customer recovery/UAT.
Real installed provenance, authorized original snapshots/archives and observed
Windows filesystem/service behavior remain separate acceptance gates.
