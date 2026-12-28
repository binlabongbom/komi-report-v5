import assert from "node:assert/strict";
import test from "node:test";
import { GroupChanged, readReportPage, ReportPending } from "../lib/report-page";

const range = { start: "2026-12-28", end: "2026-12-28" };
const current = () => true;

function page(token: string, usage: number, more = false) {
  const rows = { items: [{ usage }], next_offset: more ? 1 : null };
  return {
    overview: { totals: { usage } }, devices: { items: [{ slot: 1 }] },
    users: { ...rows, snapshot_token: token }, history: rows,
  };
}

test("one read supplies all four panels and the same period", async () => {
  const calls: string[] = [];
  const result = await readReportPage(async <T>(url: string) => {
    calls.push(url);
    return page("a", 5) as T;
  }, range, current);
  assert.deepEqual(calls, ["/api/reports/overview?include_details=true&period_start=2026-12-28&period_end=2026-12-28"]);
  assert.equal(result?.overview.totals.usage, 5);
  assert.equal(result?.history[0].usage, 5);
  assert.equal(result?.users[0].usage, 5);
  assert.equal(result?.devices.length, 1);
});

test("an arrival during calculation discards that page, then automatically fetches the new one", async () => {
  let requests = 0;
  const result = await readReportPage(async <T>() => {
    if (++requests === 1) throw new GroupChanged();
    return page("b", 6) as T;
  }, range, current);
  assert.equal(requests, 2);
  assert.equal(result?.users[0].usage, 6);
  assert.equal(result?.overview.totals.usage, 6);
});

test("a continuation uses the same snapshot for the chart and accounts", async () => {
  const calls: string[] = [];
  const result = await readReportPage(async <T>(path: string) => {
    if (path.startsWith("/api/reports/overview?")) return page("a", 5, true) as T;
    const url = new URL(path, "https://example.test");
    assert.equal(url.searchParams.get("snapshot_token"), "a");
    assert.equal(url.searchParams.get("offset"), "1");
    calls.push(url.pathname);
    return { items: [{ usage: 3 }], next_offset: null } as T;
  }, null, current);
  assert.deepEqual(calls.sort(), ["/api/reports/history", "/api/reports/users"]);
  assert.deepEqual(result?.users.map(row => row.usage), [5, 3]);
  assert.deepEqual(result?.history.map(row => row.usage), [5, 3]);
});

test("no retry loop, no silent zero, no older view after the period changes", async () => {
  for (const reason of [new ReportPending(), new GroupChanged(), new Error("unavailable")]) {
    let calls = 0;
    await assert.rejects(readReportPage(async () => { calls++; throw reason; }, null, current), reason);
    assert.equal(calls, reason instanceof GroupChanged ? 2 : 1);
  }
  let valid = true;
  const late = await readReportPage(async <T>() => {
    valid = false;
    return page("previous", 5, true) as T;
  }, range, () => valid);
  assert.equal(late, undefined);
});
