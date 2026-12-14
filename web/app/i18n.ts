export type Language = "th" | "en";

const integerFormatter = new Intl.NumberFormat("th-TH", {
  numberingSystem: "latn", maximumFractionDigits: 0,
});
const moneyFormatter = new Intl.NumberFormat("th-TH", {
  numberingSystem: "latn", minimumFractionDigits: 2, maximumFractionDigits: 2,
});

export const num = (value?: number) => integerFormatter.format(value ?? 0);
export const money = (value?: number) => moneyFormatter.format(value ?? 0);

export function tr(language: Language, thai: string, english: string) {
  return language === "th" ? thai : english;
}

const dateOptions: Intl.DateTimeFormatOptions = {
  calendar: "gregory", numberingSystem: "latn", day: "2-digit", month: "2-digit", year: "numeric",
};
const timestampFormatter = new Intl.DateTimeFormat("en-GB", {
  ...dateOptions, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

export function displayReportDay(iso: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso) || iso.startsWith("0000")) return "";
  const day = new Date(iso);
  if (Number.isNaN(day.getTime()) || day.toISOString().slice(0, 10) !== iso) return "";
  const [year, month, date] = iso.split("-");
  return `${date}/${month}/${year}`;
}

export function parseReportDay(display: string) {
  const parts = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(display);
  if (!parts) return "";
  const iso = `${parts[3]}-${parts[2]}-${parts[1]}`;
  return displayReportDay(iso) === display ? iso : "";
}

export function formatDate(value: string | null | undefined, language: Language) {
  const empty = tr(language, "ยังไม่มีข้อมูล", "No data yet");
  if (!value) return empty;
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  // A billing day is a civil date. UTC midnight must not shift to the previous day on a viewer's PC.
  if (dateOnly) return displayReportDay(value) || empty;
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return empty;
  return timestampFormatter.format(parsed);
}
