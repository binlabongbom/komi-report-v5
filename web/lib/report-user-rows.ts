import type { UserGap, UserItem } from "../app/dashboard-types";

export type UserRow = {
  key: string;
  name: string;
  type: string;
  usage: number;
  usageAvailable: boolean;
  intervalUsage: number | null;
  latest: number | null;
  review: boolean;
  gaps: Map<string, UserGap>;
  printers: Map<string, number | null>;
  sources: {identity: string; id: string; usage: number | null}[];
};

export type UserGrouping = "name" | "device";

export function buildUserRows(users: readonly UserItem[], grouping: UserGrouping = "name"): UserRow[] {
  const rows = new Map<string, UserRow>();
  for (const item of users) {
    const identity = item.report_device_identity || item.device_identity ||
      (item.device_serial_snapshot ? `serial:${item.device_serial_snapshot}` : `slot:${item.device_slot}`);
    // The API uses the same name resolver as Desktop/Excel, before pagination.
    // Older payloads without its key remain scoped to the original account;
    // a matching local ID alone must never combine different printers' users.
    const source = JSON.stringify([
      "source", item.subject_type, item.device_slot, identity, item.subject_id,
    ]);
    // สลับมุมมองจาก snapshot ชุดเดิม รักษารหัสตัวเลขและเครื่องต้นทางทุกแถว
    const key = grouping === "device" || !item.report_user_key ? source : item.report_user_key;
    const row: UserRow = rows.get(key) ?? {
      key,
      name: item.subject_name.trim() || item.subject_id,
      type: item.subject_type,
      usage: 0,
      usageAvailable: true,
      intervalUsage: null,
      latest: null,
      review: false,
      gaps: new Map<string, UserGap>(),
      printers: new Map<string, number | null>(),
      sources: [],
    };
    // ชุดเก่ายังส่งเฉพาะ usage แถวที่รอตรวจต้องไม่กลายเป็นศูนย์ในกราฟ
    const available = item.usage_available !== false;
    row.sources.push({identity, id: item.subject_id, usage: available ? item.usage : null});
    const before = row.printers.get(identity);
    if (available) row.usage += item.usage;
    row.usageAvailable = row.usage > 0 || (row.usageAvailable && available);
    row.intervalUsage = !available && !rows.has(key) ? item.interval_usage ?? null : null;
    if (item.latest_total != null) row.latest = Math.max(row.latest ?? 0, item.latest_total);
    for (const gap of item.gap_intervals ?? []) {
      // Include the account identity: two separate accounts on one printer
      // may show the same interval and quantity without being a duplicate.
      row.gaps.set(JSON.stringify([identity, item.subject_type, item.subject_id, ...gap]), gap);
    }
    row.review ||= !available || item.needs_review || row.gaps.size > 0;
    const value = (before ?? 0) + (available ? item.usage : 0);
    row.printers.set(identity, value > 0 || (available && before !== null) ? value : null);
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => b.usage - a.usage);
}
