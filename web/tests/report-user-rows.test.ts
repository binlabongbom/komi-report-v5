import assert from "node:assert/strict";
import test from "node:test";
import type { UserItem } from "../app/dashboard-types";
import { buildUserRows } from "../lib/report-user-rows";

function item(overrides: Partial<UserItem> = {}): UserItem {
  return {
    device_slot: 0, device_identity: "serial:A", device_name_snapshot: "Printer A",
    device_serial_snapshot: "A", subject_type: "user", subject_id: "123",
    subject_name: "บอม", report_user_key: "user:name:บอม", usage: 100,
    latest_total: 400, needs_review: false, warnings: [], ...overrides,
  };
}

for (const count of [2, 3]) {
  test(`one named person across ${count} printer-local IDs keeps each printer's usage`, () => {
    const inputs = [item(), item({ device_slot: 1, device_identity: "serial:B", subject_id: "456", usage: 50 }),
      item({ device_slot: 2, device_identity: "serial:C", subject_id: "789", usage: 20 })].slice(0, count);
    const [row, ...others] = buildUserRows(inputs);
    assert.deepEqual(others, []);
    assert.equal(row.name, "บอม");
    assert.equal(row.usage, count === 2 ? 150 : 170);
    assert.deepEqual([...row.printers], [["serial:A", 100], ["serial:B", 50], ["serial:C", 20]].slice(0, count));
  });
}

test("different names sharing a local ID remain different people", () => {
  const rows = buildUserRows([item(), item({ device_slot: 1, device_identity: "serial:B",
    subject_name: "วิภา", report_user_key: "user:name:วิภา", usage: 50 })]);
  assert.deepEqual(rows.map(row => [row.name, row.usage]), [["บอม", 100], ["วิภา", 50]]);
});

test("numeric placeholders stay scoped to their source even with leading zeros", () => {
  const rows = buildUserRows([item({ subject_name: "123", report_user_key: "user:slot:0:device:serial:A:id:123" }),
    item({ device_slot: 1, device_identity: "serial:B", subject_id: "00123", subject_name: "123",
      report_user_key: "user:slot:1:device:serial:B:id:00123", usage: 50 })]);
  assert.equal(rows.length, 2);
  assert.equal(rows.reduce((sum, row) => sum + row.usage, 0), 150);
});

test("User and Account Track of the same name retain their separate types", () => {
  const rows = buildUserRows([item(), item({ subject_type: "account", report_user_key: "account:name:บอม" })]);
  assert.deepEqual(rows.map(row => row.type), ["user", "account"]);
});

test("older payloads cannot merge identical IDs across slots or replacement printers", () => {
  const rows = buildUserRows([item({ report_user_key: undefined }),
    item({ report_user_key: undefined, device_slot: 1 }),
    item({ report_user_key: undefined, device_identity: "serial:NEW" })]);
  assert.equal(rows.length, 3);
  assert.equal(new Set(rows.map(row => row.key)).size, 3);
});

test("canonical printer identity joins legacy records once and retains review/latest state", () => {
  const inputs = [item({ device_identity: "slot:0", report_device_identity: "serial:A", usage: 5 }),
    item({ report_device_identity: "serial:A", usage: 7, latest_total: 500, needs_review: true })];
  const before = structuredClone(inputs);
  const [row] = buildUserRows(inputs);
  assert.equal(row.usage, 12);
  assert.deepEqual([...row.printers], [["serial:A", 12]]);
  assert.equal(row.latest, 500);
  assert.equal(row.review, true);
  assert.deepEqual(inputs, before);
});

test("empty payload and unnamed older record render without an invented name", () => {
  assert.deepEqual(buildUserRows([]), []);
  const [row] = buildUserRows([item({ subject_name: " ", report_user_key: undefined })]);
  assert.equal(row.name, "123");
});


test("gap references deduplicate without inflating observed usage or inventing a reading", () => {
  const gap = ["2027-01-29T22:00:00+07:00", "2027-02-01T08:00:00+07:00", 101, "A"] as const;
  const [row] = buildUserRows([
    item({ usage: 0, latest_total: null, gap_intervals: [gap] }),
    item({ usage: 10, latest_total: 2711, gap_intervals: [gap] }),
  ]);
  assert.equal(row.usage, 10);
  assert.equal(row.latest, 2711);
  assert.equal(row.review, true);
  assert.deepEqual([...row.gaps.values()], [gap]);
  const [unread] = buildUserRows([item({ usage: 0, latest_total: null, gap_intervals: [gap] })]);
  assert.equal(unread.latest, null);
  assert.equal(unread.usage, 0);
});

test("unknown and interval-only rows keep review and never add an amount to a measured printer", () => {
  const pending = item({ usage: 0, usage_available: false, interval_usage: 8 });
  const [single] = buildUserRows([pending]);
  assert.equal(single.usageAvailable, false);
  assert.equal(single.intervalUsage, 8);
  assert.equal(single.printers.get("serial:A"), null);
  assert.equal(single.review, true);
  const measured = item({ usage: 5, usage_available: true, device_identity: "serial:B", device_slot: 1 });
  for (const input of [[pending, measured], [measured, pending]]) {
    const [mixed] = buildUserRows(input);
    assert.equal(mixed.usage, 5);
    assert.equal(mixed.usageAvailable, true);
    assert.equal(mixed.intervalUsage, null);
    assert.equal(mixed.review, true);
    assert.equal(mixed.printers.get("serial:A"), null);
    assert.equal(mixed.printers.get("serial:B"), 5);
  }
  assert.equal(buildUserRows([pending, pending])[0].intervalUsage, null);
});

test("สลับแถวตามชื่อและเครื่องจากหลักฐานเดิม รหัสแต่ละเครื่องคงเลขศูนย์นำหน้า", () => {
  const data = ["001", "007", "015"].map((id, i) => item({
    device_slot: i, device_identity: "serial:" + i, subject_id: id, subject_name: "AT1",
    report_user_key: "user:name:AT1", usage: [10, 20, 5][i],
  }));
  const [combined] = buildUserRows(data, "name");
  assert.equal(combined.usage, 35);
  assert.deepEqual(combined.sources.map(s => [s.id, s.usage]), [["001", 10], ["007", 20], ["015", 5]]);
  const separate = buildUserRows(data, "device");
  assert.deepEqual(separate.map(row => row.usage), [20, 10, 5]);
  assert.equal(new Set(separate.map(row => row.key)).size, 3);
  assert.deepEqual(buildUserRows(data, "name"), [combined]);
  const other = item({subject_name: "at1", report_user_key: "user:name:at1", usage: 1});
  assert.deepEqual(buildUserRows([...data, other]).map(row => row.usage), [35, 1]);
});
