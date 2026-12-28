import type { Device, HistoryItem, Overview, UserItem } from "../app/dashboard-types";

export type DateRange = { start: string; end: string };
type Page<T> = { items: T[]; next_offset: number | null; snapshot_token?: string };
type Read = <T>(url: string) => Promise<T>;
type BrowserReport = {
  overview: Overview;
  history: Page<HistoryItem>;
  devices: { items: Device[] };
  users: Page<UserItem> & { snapshot_token: string };
};

export class GroupChanged extends Error {}
export class ReportPending extends Error {}

function reportUrl(path: string, range: DateRange | null, extra: Record<string, string>) {
  const params = new URLSearchParams(extra);
  if (range?.start) params.set("period_start", range.start);
  if (range?.end) params.set("period_end", range.end);
  return path + "?" + params.toString();
}

export async function allPages<T>(
  read: Read, path: string, range: DateRange | null, extra: Record<string, string>,
  first?: Page<T>, token?: string,
) {
  const items: T[] = [];
  let offset = 0;
  let page = first;
  for (;;) {
    page ??= await read<Page<T>>(reportUrl(path, range, {
      ...extra, limit: "500", offset: String(offset), ...(token ? { snapshot_token: token } : {}),
    }));
    if (token && page.snapshot_token && token !== page.snapshot_token) throw new GroupChanged();
    items.push(...page.items);
    if (page.next_offset == null) return items;
    if (page.next_offset <= offset) throw new Error("Invalid report page");
    token ??= page.snapshot_token;
    offset = page.next_offset;
    page = undefined;
  }
}

export async function readReportPage(read: Read, range: DateRange | null, current: () => boolean) {
  // Never mix an older overview with rows arriving on a newer group revision.
  for (let attempt = 0; current(); attempt++) {
    try {
      const data = await read<BrowserReport>(reportUrl("/api/reports/overview", range, { include_details: "true" }));
      if (!current()) return;
      const token = data.users.snapshot_token;
      if (!token) throw new ReportPending();
      const [history, users] = await Promise.all([
        allPages(read, "/api/reports/history", range, { granularity: "daily" }, data.history, token),
        allPages(read, "/api/reports/users", range, {}, data.users, token),
      ]);
      if (current()) return { overview: data.overview, devices: data.devices.items, history, users };
      return;
    } catch (error) {
      if (!(error instanceof GroupChanged) || attempt > 0) throw error;
    }
  }
}
