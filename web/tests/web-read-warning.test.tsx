import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { CloudPrinters } from "../app/cloud-report-views";
import type { Overview, SyncStatus } from "../app/dashboard-types";
import { formatDate } from "../app/i18n";
import { SystemView, WebReadWarning } from "../app/report-views";

const device = {
  slot: 0, name: "Fixture", host: "192.0.2.42", model: "", serial: "SYNTH",
  status: "online", status_detail: "WEB / Meter [KOMI-AUTH-002]", last_total: 120,
  last_checked_at: "2026-07-01T09:12:00+07:00", last_success_at: "2026-07-01T08:02:00+07:00",
  next_poll_at: null, sample_count_today: 1, heartbeat_count_today: 2, last_cache_status: "",
};

test("SNMP online and Web failure are both visible with the earlier Web success", () => {
  const sync: SyncStatus = {
    devices: [device], timeline: [], server_time: device.last_checked_at, snmp_interval_minutes: 5,
  };
  for (const language of ["en", "th"] as const) {
    const html = renderToStaticMarkup(<SystemView sync={sync} language={language} loading={false}
      failures={[]} settings={null} onRetry={() => {}}/>);
    assert.ok(html.includes(language === "en" ? "Online" : "ออนไลน์"));
    assert.ok(html.includes(language === "en" ? "Web sign-in rejected" : "Web ปฏิเสธการเข้าสู่ระบบ"));
    assert.ok(html.includes(formatDate(device.last_success_at, language)));
    assert.ok(html.includes(formatDate(device.last_checked_at, language)));
  }
});

test("printer identity checks distinguish a changed serial from a missing one", () => {
  for (const [code, th, en] of [
    ["KOMI-SNMP-003", "Serial เปลี่ยน", "Serial changed"],
    ["KOMI-SNMP-004", "ยังยืนยัน Serial ไม่ได้", "Serial unverified"],
  ]) {
    const status_detail = "SNMP / Serial [" + code + "]";
    for (const language of ["en", "th"] as const) {
      const html = renderToStaticMarkup(<WebReadWarning device={{...device, status_detail}} language={language}/>);
      assert.ok(html.includes(language === "en" ? en : th));
      assert.ok(html.includes(formatDate(device.last_success_at, language)));
      assert.ok(!html.includes(formatDate(device.last_checked_at, language)));
    }
    const raw = {...device, status_detail: status_detail + " private"};
    assert.equal(renderToStaticMarkup(<WebReadWarning device={raw} language="en"/>), "");
  }
});

test("report retains review and scopes the Web warning to the current printer", () => {
  const usage = {held_days: 1, total: 8, color: 4, bw: 4, scan: 0, net_cost: 18};
  const overview = {
    totals: usage,
    devices: [true, false].map(current => ({
      ...device, usage, device_identity: current ? "serial:SYNTH" : "serial:OLD", is_current_identity: current,
    })),
  } as unknown as Overview;
  const html = renderToStaticMarkup(<CloudPrinters overview={overview} history={[]} devices={[device]} language="en"/>);
  assert.equal(html.match(/KOMI-AUTH-002/g)?.length, 1);
  assert.equal(html.match(/>Incomplete</g)?.length, 2);
  assert.ok(!html.includes(">Review<"));
});

test("recovery clears warnings and unstructured diagnostics never render", () => {
  for (const status_detail of ["", "fixture-private", device.status_detail + " fixture-private"]) {
    assert.equal(renderToStaticMarkup(<WebReadWarning device={{...device, status_detail}} language="th"/>), "");
  }
});
