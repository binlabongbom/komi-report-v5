import type { UserGap, UserItem } from "../app/dashboard-types";

export type UserRow = {
  key: string;
  name: string;
  type: string;
  usage: number;
  latest: number | null;
  review: boolean;
  gaps: Map<string, UserGap>;
  printers: Map<string, number>;
};

export function buildUserRows(users: readonly UserItem[]): UserRow[] {
  const rows = new Map<string, UserRow>();
  for (const item of users) {
    const identity = item.report_device_identity || item.device_identity ||
      (item.device_serial_snapshot ? `serial:${item.device_serial_snapshot}` : `slot:${item.device_slot}`);
    // The API uses the same name resolver as Desktop/Excel, before pagination.
    // Older payloads without its key remain scoped to the original account;
    // a matching local ID alone must never combine different printers' users.
    const key = item.report_user_key || JSON.stringify([
      "source", item.subject_type, item.device_slot, identity, item.subject_id,
    ]);
    const row = rows.get(key) ?? {
      key,
      name: item.subject_name.trim() || item.subject_id,
      type: item.subject_type,
      usage: 0,
      latest: null,
      review: false,
      gaps: new Map<string, UserGap>(),
      printers: new Map<string, number>(),
    };
    row.usage += item.usage;
    if (item.latest_total != null) row.latest = Math.max(row.latest ?? 0, item.latest_total);
    for (const gap of item.gap_intervals ?? []) {
      // Include the account identity: two separate accounts on one printer
      // may show the same interval and quantity without being a duplicate.
      row.gaps.set(JSON.stringify([identity, item.subject_type, item.subject_id, ...gap]), gap);
    }
    row.review ||= item.needs_review || row.gaps.size > 0;
    row.printers.set(identity, (row.printers.get(identity) ?? 0) + item.usage);
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => b.usage - a.usage);
}
