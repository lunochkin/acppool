// A time as a board writes it: relative within a day ("5 min", "15 h"), the day past that ("18 Nov"), and the exact
// time on hover (stamp). An instant is an ISO string, a timestamp in ms or a Date; YYYY-MM-DD reads as that local day.
export type At = string | number | Date;
export const date = (at: At) => (at instanceof Date ? at : new Date(typeof at === "string" && at.length === 10 ? at + "T12:00" : at));
export const dayMonth = (at: At) => date(at).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
export const stamp = (at: At) => date(at).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });

export function ago(at: string) {
  const s = (Date.now() - +new Date(at)) / 1000;
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return dayMonth(at);
}
export const clock = (at: At) => date(at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
