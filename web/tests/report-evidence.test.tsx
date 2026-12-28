import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { CloudOverview, CloudPrinters, CloudUsers, currentPrinterMeter } from "../app/cloud-report-views";
import type { DeviceUsage, HistoryItem, Overview } from "../app/dashboard-types";
import type { Language } from "../app/i18n";
import { UsageView } from "../app/report-views";

function sample(value: number, net: number, days: number, available = true): DeviceUsage {
  const serial = days ? "PENDING" : "POSTED";
  const identity = "serial:" + serial;
  return {
    device_identity: identity, slot: days ? 0 : 1, serial, name: serial, is_current_identity: true,
    status: "online", host: "", status_detail: "", last_total: 100,
    usage: {
      total: value, color: 0, bw: value, scan: 0, day_count: days ? 0 : 1, net_cost: net,
      confirmed_total: days ? 0 : value, confirmed_net_cost: days ? 0 : net,
      provisional_total: days ? value : 0, provisional_net_cost: days ? net : 0,
      held_days: 0, incomplete_days: 0, provisional_days: days, provisional_cost_available: available,
    },
  } as DeviceUsage;
}

function report(...devices: DeviceUsage[]): Overview {
  const sum = (value: (u: DeviceUsage["usage"]) => number) =>
    devices.reduce((n, item) => n + value(item.usage), 0);
  const usage = sum(u => u.total);
  return {
    empty: !devices.length, devices,
    totals: {
      usage, bw: usage, color: 0, scan: 0, print_available: true, copy_available: true,
      print_color: 0, print_bw: usage, copy_color: 0, copy_bw: 0, gross_cost: sum(u => u.net_cost),
      net_cost: sum(u => u.net_cost), confirmed_usage: sum(u => u.confirmed_total),
      confirmed_net_cost: sum(u => u.confirmed_net_cost), provisional_usage: sum(u => u.provisional_total),
      provisional_net_cost: sum(u => u.provisional_net_cost), provisional_days: sum(u => u.provisional_days),
      held_days: sum(u => u.held_days), incomplete_days: sum(u => u.incomplete_days),
      provisional_cost_available: devices.every(d => !d.usage.provisional_days || d.usage.provisional_cost_available),
    },
    data_quality: { mixed_identity_slots: [], historical_identity_slots: [] },
  } as unknown as Overview;
}

function views(overview: Overview, language: Language = "en") {
  return [
    renderToStaticMarkup(<CloudOverview overview={overview} history={[]} users={[]} loading={false} language={language}/>),
    renderToStaticMarkup(<CloudPrinters overview={overview} history={[]} devices={overview.devices} language={language}/>),
  ];
}

const kpis = (html: string) => [...html.matchAll(/<article class="cloud-kpi[^"]*">[\s\S]*?<strong>([^<]*)<\/strong>/g)].map(m => m[1]);
const posted = sample(5, 4.6, 0);
const pending = sample(17, 0, 1, false);

for (const language of ["en", "th"] as const) {
  test(language + " distinguishes an ID-only account from measured zero and an interval", () => {
    const overview = report(posted);
    const profile = {
      device_slot: 1, device_identity: posted.device_identity, device_name_snapshot: posted.name,
      device_serial_snapshot: posted.serial, subject_type: "account", subject_id: "1", subject_name: "Fixture",
      usage: 0, latest_total: 8, needs_review: true, warnings: [],
    };
    const render = (available: boolean, interval: number | null) => renderToStaticMarkup(
      <CloudUsers users={[{...profile, usage_available: available, interval_usage: interval}]}
        overview={overview} language={language}/>);
    const unknown = render(false, null);
    assert.deepEqual(kpis(unknown), ["1", "—", "—", "—"]);
    assert.ok(unknown.includes(language === "en" ? "<td>Unknown</td>" : "<td>ยังระบุไม่ได้</td>"));
    const partial = render(false, 3);
    assert.ok(partial.includes(language === "en" ? "<td>Interval +3</td>" : "<td>ช่วง +3</td>"));
    assert.deepEqual(kpis(partial), ["1", "—", "—", "—"]);
    assert.deepEqual(kpis(render(true, null)), ["1", "0", "0", "0"]);
  });

  test(language + " hides incomplete total without hiding the priced printer or known pages", () => {
    // วันแรกมีราคาครบ อีกวันมีราคาเพียงบางส่วน จึงแสดงยอดเฉพาะส่วนที่ยืนยันได้
    for (const partial of [pending, sample(17, 1.4, 2, false)]) {
      const html = views(report(posted, partial), language);
      for (const view of html) {
        assert.ok(kpis(view).includes("22"));
        assert.equal(kpis(view).at(-1), "—");
        assert.ok(view.includes(language === "en" ? "Cost unavailable" : "ยังคำนวณค่าใช้จ่ายไม่ได้"));
        assert.ok(view.includes(language === "en" ? "Confirmed" : "ยืนยันแล้ว"));
        assert.ok(view.includes("4.60"));
      }
      assert.ok(html[1].includes("<td>฿4.60</td>"));
      assert.ok(html[1].includes("<td>—</td>"));
      assert.doesNotMatch(html[1], /฿(0\.00|1\.40)/);
    }
  });

  test(language + " distinguishes no evidence from an observed zero", () => {
    for (const html of views(report(), language)) {
      assert.equal(kpis(html).length, 0);
      // ภาพรวมอาจว่างทั้งเมื่อไม่ได้อ่านและเมื่อมีเพียงมิเตอร์ตั้งต้น
      assert.ok(html.includes(language === "en" ? "No usage records in this period" : "ยังไม่มีรายการใช้งานในช่วงนี้"));
      assert.doesNotMatch(html, /No readings in this period|ไม่มีข้อมูลการอ่านในช่วงนี้/);
    }
    for (const html of views(report(sample(0, 0, 0)), language)) {
      assert.equal(kpis(html).at(-1), "0.00");
      assert.ok(kpis(html).includes("0"));
    }
  });

  test(language + " labels priced provisional data even for previous periods and genuine free usage", () => {
    const rows = views(report(posted, sample(17, 26.8, 2)), language);
    for (const view of rows) {
      assert.equal(kpis(view).at(-1), "~31.40");
      assert.ok(view.includes(language === "en" ? "Provisional" : "ยอดชั่วคราว"));
      assert.ok(view.includes("26.80") && view.includes("4.60"));
    }
    assert.ok(rows[1].includes("<td>~฿26.80</td>"));
    for (const html of views(report(sample(2, 0, 1)), language)) assert.equal(kpis(html).at(-1), "~0.00");
  });

  test(language + " history uses the same evidence rules and never assumes pending means today", () => {
    const history = [pending, sample(17, 26.8, 2)].map((r,i) => ({
      ...report(r).totals, period_start: "2026-01-0" + (i + 1), period_end: "2026-01-0" + (i + 1),
      mixed_identity_slots: [], device_identities: [r.device_identity],
    }));
    const html = renderToStaticMarkup(<UsageView history={history as HistoryItem[]} granularity="daily"
      onGranularity={()=>{}} loading={false} language={language}/>);
    assert.doesNotMatch(html, /Daily Cache|฿0\.00/);
    assert.ok(html.includes("<td>—</td>") && html.includes("~฿26.80"));
    assert.ok(html.includes(language === "en" ? "Cost unavailable" : "ยังคำนวณค่าใช้จ่ายไม่ได้"));
  });
}

test("review flags survive missing data, replacements and an available subtotal", () => {
  const held = sample(0, 0, 0);
  held.usage.day_count = 0;
  held.usage.held_days = 1;
  for (const html of views(report(held))) {
    assert.ok(html.includes("Incomplete data"));
    assert.ok(!kpis(html).includes("0.00"));
  }
  for (const html of views(report(held, posted))) {
    assert.ok(html.includes("Incomplete data"));
    assert.equal(kpis(html).at(-1), "4.60");
    assert.ok(html.includes("Partial total"));
  }
  const replaced = report(posted);
  replaced.data_quality.mixed_identity_slots = [0];
  for (const html of views(replaced)) assert.ok(html.includes("Incomplete data"));
});

test("meter detail never borrows a replacement printer's meter from the same slot", () => {
  const live = {...posted, last_total: 1234};
  assert.equal(currentPrinterMeter(null, [live]), null);
  assert.equal(currentPrinterMeter(posted, [live]), 1234);
  assert.equal(currentPrinterMeter({...posted, is_current_identity:false, last_total:null}, [live]), null);
  assert.equal(currentPrinterMeter(posted, [{...live, serial:"OTHER"}]), null);
  assert.equal(currentPrinterMeter(posted, [{...live, slot:2}]), null);
  const address = {...posted, device_identity:"host:192.0.2.7", serial:"", host:"192.0.2.7"};
  assert.equal(currentPrinterMeter(address, [{...address, last_total:0}]), 0);
  assert.equal(currentPrinterMeter(address, [{...address, host:"192.0.2.8"}]), null);
  assert.equal(currentPrinterMeter(address, [{...address, serial:"OTHER"}]), null);
});

test("held-only reports preserve the Web error and do not show a zero price", () => {
  const held = sample(0, 0, 0);
  held.usage.day_count = 0;
  held.usage.incomplete_days = 1;
  held.status_detail = "WEB / Meter [KOMI-AUTH-002]";
  const [, printers] = views(report(held));
  assert.ok(printers.includes("KOMI-AUTH-002"));
  assert.ok(printers.includes("Incomplete data"));
  assert.ok(printers.includes("<td>—</td>"));
  assert.doesNotMatch(printers, /฿0\.00/);
});

test("absent account evidence is independent of the meter and differs from a measured zero", () => {
  const overview = report(posted);
  const unknown = renderToStaticMarkup(<CloudUsers users={[]} overview={overview} language="en"/>);
  assert.ok(unknown.includes("No user or account data"));
  assert.equal(kpis(unknown).length, 0);
  const known = renderToStaticMarkup(<CloudUsers users={[{
    device_slot: 1, device_identity: posted.device_identity, device_name_snapshot: posted.name,
    device_serial_snapshot: posted.serial, subject_type: "account", subject_id: "1", subject_name: "Fixture",
    usage: 0, latest_total: 0, needs_review: false, warnings: [],
  }]} overview={overview} language="en"/>);
  assert.deepEqual(kpis(known), ["1", "0", "0", "0"]);
});

test("a subtotal of known account days is never labelled as the whole meter", () => {
  const users = ["1", "2"].map((id, index) => ({
    device_slot: 1, device_identity: posted.device_identity, device_name_snapshot: posted.name,
    device_serial_snapshot: posted.serial, subject_type: "account", subject_id: id, subject_name: id,
    usage: index ? 0 : 5, latest_total: 7, usage_available: !index, needs_review: Boolean(index), warnings: [],
  }));
  for (const language of ["th", "en"] as const) {
    const html = renderToStaticMarkup(<CloudUsers users={users} overview={report(posted)} language={language}/>);
    assert.deepEqual(kpis(html), ["2", "5", "5", "5"]);
    assert.ok(html.includes(language === "th" ? "ยอดที่ระบุวันได้" : "Usage with a confirmed day"));
    assert.doesNotMatch(html, /ยอดใช้งานรวม|Total usage|ควรตรวจสอบ|รอตรวจ|>Review</);
  }
});

test("รายงานผู้ใช้ให้เลือกสองโหมดและเห็นรหัสทั้งสามเครื่องในแถวรวม", () => {
  const users = ["001", "007", "015"].map((id, i) => ({
    device_slot: i, device_identity: "serial:" + i, device_name_snapshot: "Test " + i,
    device_serial_snapshot: String(i), subject_type: "user", subject_id: id, subject_name: "AT1",
    report_user_key: "user:name:AT1", usage: [10, 20, 5][i], latest_total: null, needs_review: false, warnings: [],
  }));
  const html = renderToStaticMarkup(<CloudUsers users={users} overview={report(posted)} language="th"/>);
  assert.deepEqual(kpis(html), ["1", "35", "35", "35"]);
  for (const text of ["รวมตามชื่อ User", "แยกตามเครื่อง", "ID 001", "ID 007", "ID 015"]) {
    assert.ok(html.includes(text), text);
  }
});

test("เปลี่ยนเครื่องที่จุดเดิมแล้วแยกที่มาของ ID เดียวกันทั้งกราฟและตารางผู้ใช้", () => {
  const old = {...sample(5, 1, 0), name: "Finance", serial: "LAB-0001", device_identity: "serial:LAB-0001", is_current_identity: false};
  const current = {...sample(4, 0.8, 0), name: "Finance", serial: "LAB-0002", device_identity: "serial:LAB-0002"};
  const render = (devices: DeviceUsage[], language: Language, grouped: boolean) => {
    const users = devices.map(d => ({
      device_slot: d.slot, device_identity: d.device_identity, device_name_snapshot: d.name,
      device_serial_snapshot: d.serial, subject_type: "user", subject_id: "123", subject_name: "AT1",
      report_user_key: grouped ? "user:name:AT1" : undefined,
      usage: d.usage.total, latest_total: null, needs_review: false, warnings: [],
    }));
    return renderToStaticMarkup(<CloudUsers users={users} overview={report(...devices)} language={language}/>);
  };
  for (const language of ["th", "en"] as const) {
    for (const grouped of [true, false]) {
      const html = render([old, current], language, grouped);
      assert.deepEqual(kpis(html).slice(0, 2), [grouped ? "1" : "2", "9"]);
      for (const label of ["Finance · ••••0001", "Finance · ••••0002"]) {
        assert.ok(html.includes(`<strong>${label}</strong>`), label);
        assert.ok(html.includes(`<div>${label} · ID 123</div>`), label);
      }
      assert.ok(!html.includes("LAB-"));
    }
    assert.ok(render([current], language, true).includes("<div>Finance · ID 123</div>"));
    const another = {...current, serial: "NEW-0001", device_identity: "serial:NEW-0001"};
    const matching = render([another, old], language, true);
    assert.ok(matching.includes("Finance · ••••0001 · #1 · ID 123"));
    assert.ok(matching.includes("Finance · ••••0001 · #2 · ID 123"));
  }
});

test("three printers preserve priced rows and isolate unavailable cost", () => {
  const other = {...sample(3, 7, 1), device_identity:"serial:OTHER", slot:2, serial:"OTHER"};
  const [overview, printers] = views(report(posted, pending, other));
  assert.equal(kpis(overview).at(-1), "—");
  assert.ok(kpis(overview).includes("25"));
  assert.ok(printers.includes("<td>฿4.60</td>"));
  assert.ok(printers.includes("<td>~฿7.00</td>"));
  assert.ok(printers.includes("<td>—</td>"));
});
