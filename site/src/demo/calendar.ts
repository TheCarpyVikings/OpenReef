/*
 * The demo tank was recorded on one day; a visitor opens it on another. This
 * moves everything recorded onto the visitor's calendar, by whole days, on
 * their own wall clock: a 09:00 water change stays at 09:00 and "yesterday"
 * stays yesterday. The panel's idea of "now" is held at the recorded time of
 * day, so times the backend wrote as text ("18:30", "due in 8 h") stay right.
 */

type Day = [year: number, month: number, day: number];
type Move = (day: Day) => Day;
type Period = "week" | "month";

const DAY_MS = 86_400_000;
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
  "October", "November", "December"];
const SHORT_MONTHS = MONTHS.map((name) => name.slice(0, 3));
const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const LONG = MONTHS.join("|");
const SHORT = SHORT_MONTHS.join("|");

/** Every way the backend writes a date: a stamp, "21–27 December 2026",
 * "28 Dec – 3 Jan 2027", "December 2026", and "Wed 30 Dec" or "30 Dec". */
const DATES = new RegExp([
  String.raw`\b(?<date>\d{4}-\d\d-\d\d)(?:T(?<time>\d\d:\d\d(?::\d\d(?:\.\d+)?)?)(?<zone>Z|[+-]\d\d:\d\d)?)?`,
  String.raw`\b(?<weekDay>\d{1,2})–\d{1,2} (?<weekMonth>${LONG}) (?<weekYear>\d{4})`,
  String.raw`\b(?<fromDay>\d{1,2}) (?<fromMonth>${SHORT}) – \d{1,2} (?<toMonth>${SHORT}) (?<toYear>\d{4})`,
  String.raw`\b(?<monthName>${LONG}) (?<monthYear>\d{4})`,
  String.raw`(?<weekday>\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?\b(?<dayOnly>\d{1,2}) (?<dayMonth>${SHORT})\b`,
].join("|"), "g");

const pad = (n: number) => String(n).padStart(2, "0");
const utc = ([y, m, d]: Day) => Date.UTC(y, m - 1, d);
const dayOf = (ms: number): Day => {
  const at = new Date(ms);
  return [at.getUTCFullYear(), at.getUTCMonth() + 1, at.getUTCDate()];
};
const parseDay = (text: string): Day => text.slice(0, 10).split("-").map(Number) as Day;
const monday = (day: Day) => utc(day) - ((new Date(utc(day)).getUTCDay() + 6) % 7) * DAY_MS;

const byDays = (count: number): Move => (day) => dayOf(utc(day) + count * DAY_MS);
const byMonths = (count: number): Move => ([y, m, d]) => {
  const last = new Date(Date.UTC(y, m + count, 0));
  return [last.getUTCFullYear(), last.getUTCMonth() + 1, Math.min(d, last.getUTCDate())];
};

function localOffset(day: Day, time: string): string {
  const [hour, minute] = time.split(":").map(Number);
  const east = -new Date(day[0], day[1] - 1, day[2], hour, minute).getTimezoneOffset();
  const size = Math.abs(east);
  return `${east < 0 ? "-" : "+"}${pad(Math.floor(size / 60))}:${pad(size % 60)}`;
}

/** A week's name, as custom_components/openreef/report.py writes it. */
function weekName(first: number): string {
  const [y, m, d] = dayOf(first);
  const [lastY, lastM, lastD] = dayOf(first + 6 * DAY_MS);
  if (m === lastM) return `${d}–${lastD} ${MONTHS[m - 1]} ${y}`;
  return `${d} ${SHORT_MONTHS[m - 1]} – ${lastD} ${SHORT_MONTHS[lastM - 1]} ${lastY}`;
}

export class Calendar {
  private readonly recorded: Day;
  /** Whole days between the recording and this visit. */
  readonly days: number;
  private readonly moves: Record<"day" | Period, Move>;

  constructor(recordedAt: string, today = new Date()) {
    const recorded = this.recorded = parseDay(recordedAt);
    const visited: Day = [today.getFullYear(), today.getMonth() + 1, today.getDate()];
    this.days = Math.round((utc(visited) - utc(recorded)) / DAY_MS);
    this.moves = {
      day: byDays(this.days),
      week: byDays(Math.round((monday(visited) - monday(recorded)) / DAY_MS)),
      month: byMonths((visited[0] - recorded[0]) * 12 + visited[1] - recorded[1]),
    };
  }

  /** Move a payload by days, or a report by whole weeks or months. */
  move<T>(node: T, by: "day" | Period = "day"): T {
    return this.moveAll(node, by) as T;
  }

  private moveAll(node: any, by: "day" | Period): any {
    if (typeof node === "string") return this.moveText(node, by);
    if (typeof node === "number") return this.moveEpoch(node);
    if (Array.isArray(node)) return node.map((item) => this.moveAll(item, by));
    if (!node || typeof node !== "object") return node;
    const moved = Object.fromEntries(
      Object.entries(node).map(([key, value]) => [this.moveText(key, by), this.moveAll(value, by)]));
    if (typeof moved.day === "string" && WEEKDAYS.includes(moved.label)) {
      moved.label = WEEKDAYS[new Date(utc(parseDay(moved.day))).getUTCDay()];
    }
    return moved;
  }

  private moveText(text: string, by: "day" | Period): string {
    if (by === "month") {
      if (SHORT_MONTHS.includes(text)) return this.shortMonth(text);
      text = text.replace(new RegExp(String.raw`\b(${SHORT}) to (${SHORT})\b`), (_all, from, to) =>
        `${this.shortMonth(from)} to ${this.shortMonth(to)}`);
    }
    return text.replace(DATES, (...match) => {
      const at = match[match.length - 1] as Record<string, string | undefined>;
      if (at.date) {
        const day = this.moves[by](parseDay(at.date));
        const date = `${day[0]}-${pad(day[1])}-${pad(day[2])}`;
        return at.time ? `${date}T${at.time}${at.zone ? localOffset(day, at.time) : ""}` : date;
      }
      if (at.weekDay) {
        return this.weekFrom([Number(at.weekYear), MONTHS.indexOf(at.weekMonth!) + 1, Number(at.weekDay)]);
      }
      if (at.fromDay) {
        const month = SHORT_MONTHS.indexOf(at.fromMonth!) + 1;
        const crossesNewYear = month > SHORT_MONTHS.indexOf(at.toMonth!) + 1;
        return this.weekFrom([Number(at.toYear) - Number(crossesNewYear), month, Number(at.fromDay)]);
      }
      if (at.monthName) {
        const [y, m] = this.moves.month([Number(at.monthYear), MONTHS.indexOf(at.monthName) + 1, 1]);
        return `${MONTHS[m - 1]} ${y}`;
      }
      const [y, m, d] = this.moves[by](this.nearest(SHORT_MONTHS.indexOf(at.dayMonth!) + 1, Number(at.dayOnly)));
      const weekday = at.weekday ? `${WEEKDAYS[new Date(utc([y, m, d])).getUTCDay()].slice(0, 3)} ` : "";
      return `${weekday}${d} ${SHORT_MONTHS[m - 1]}`;
    });
  }

  /** A moment written as a number, in ms or in s. Nothing else on this tank is that large. */
  private moveEpoch(value: number): number {
    const unit = value > 1e12 ? 1 : 1000;
    if (value < 1e9) return value;
    const at = new Date(value * unit);
    const local = new Date(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate() + this.days, at.getUTCHours(),
      at.getUTCMinutes(), at.getUTCSeconds(), at.getUTCMilliseconds());
    return local.getTime() / unit;
  }

  private weekFrom(first: Day): string {
    return weekName(monday(this.moves.week(first)));
  }

  private shortMonth(name: string): string {
    return SHORT_MONTHS[this.moves.month([this.recorded[0], SHORT_MONTHS.indexOf(name) + 1, 1])[1] - 1];
  }

  /** The date nearest the recording, for one written without its year. */
  private nearest(month: number, day: number): Day {
    const [year] = this.recorded;
    const away = (y: number) => Math.abs(utc([y, month, day]) - utc(this.recorded));
    return [[year, year - 1, year + 1].sort((a, b) => away(a) - away(b))[0], month, day];
  }

  /** The recording's own time, in ms, for a moment on the visitor's clock. */
  recordedMs(ms: number): number {
    const at = new Date(ms);
    return Date.UTC(at.getFullYear(), at.getMonth(), at.getDate(), at.getHours(), at.getMinutes(), at.getSeconds())
      - this.days * DAY_MS;
  }
}

/** Hold this page's clock at the recorded time of day. It keeps ticking from there. */
export function holdShowroomTime(recordedAt: string): void {
  const RealDate = Date;
  const [hour, minute] = recordedAt.slice(11, 16).split(":").map(Number);
  const opened = RealDate.now();
  const showroom = new RealDate(opened).setHours(hour, minute, 0, 0);
  const now = () => RealDate.now() - opened + showroom;
  window.Date = new Proxy(RealDate, {
    construct: (target, args: []) => (args.length ? new target(...args) : new target(now())),
    apply: (target) => new target(now()).toString(),
    get: (target, key) => (key === "now" ? now : Reflect.get(target, key)),
  });
}
