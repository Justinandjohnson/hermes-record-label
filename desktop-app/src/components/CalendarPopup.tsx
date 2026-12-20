import { useEffect, useMemo, useRef, useState } from "react";
import { getCalendarFeed, type CalendarFeedEvent } from "../lib/hermes-bridge";

const KIND_LABELS: Record<string, string> = { export: "Export", saved: "Saved", session: "Inferred session", release: "Release", review: "Review" };
const KIND_DOTS: Record<string, string> = { export: "bg-label-500", saved: "bg-sky-400", session: "bg-violet-400", release: "bg-emerald-400", review: "bg-amber-300" };
const dayKey = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
function eventDay(event: CalendarFeedEvent) {
  if (/^\d{4}-\d{2}-\d{2}$/.test(event.date)) return event.date;
  const date = new Date(event.date);
  return Number.isNaN(date.getTime()) ? "" : dayKey(date);
}

export default function CalendarPopup({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [month, setMonth] = useState(() => new Date());
  const [selected, setSelected] = useState(() => dayKey(new Date()));
  const [events, setEvents] = useState<CalendarFeedEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [calendarName, setCalendarName] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    let active = true;
    const refresh = async () => {
      try {
        const feed = await getCalendarFeed();
        if (active) {
          setEvents(feed.events);
          setConnected(feed.connected);
          setCalendarName(feed.calendar_name ?? null);
          setError("");
        }
      } catch { if (active) setError("Could not load calendar activity."); }
      finally { if (active) setLoading(false); }
    };
    void refresh();
    const interval = window.setInterval(refresh, 30000);
    return () => { active = false; window.clearInterval(interval); };
  }, []);

  const byDay = useMemo(() => {
    const days = new Map<string, CalendarFeedEvent[]>();
    for (const event of events) {
      const key = eventDay(event);
      if (key) days.set(key, [...(days.get(key) ?? []), event]);
    }
    return days;
  }, [events]);
  const activityMonths = Array.from(new Set(Array.from(byDay.keys(), (key) => key.slice(0, 7)))).sort().reverse();
  const jumpMonth = (key: string) => {
    if (!key) return;
    const firstActivity = Array.from(byDay.keys()).filter((day) => day.startsWith(key)).sort()[0];
    setMonth(new Date(`${key}-01T12:00:00`));
    setSelected(firstActivity ?? `${key}-01`);
  };
  const first = new Date(month.getFullYear(), month.getMonth(), 1);
  const start = new Date(first.getFullYear(), first.getMonth(), 1 - first.getDay());
  const dates = Array.from({ length: 42 }, (_, index) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + index));
  const moveMonth = (delta: number) => {
    const next = new Date(month.getFullYear(), month.getMonth() + delta, 1);
    setMonth(next); setSelected(dayKey(next));
  };
  const today = () => { const now = new Date(); setMonth(now); setSelected(dayKey(now)); };
  const dayEvents = byDay.get(selected) ?? [];
  return (
    <dialog ref={dialog} onCancel={onClose} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="m-auto max-h-[90vh] w-[min(94vw,780px)] overflow-hidden rounded-2xl border border-zinc-700 bg-surface-1 p-0 text-zinc-100 shadow-2xl backdrop:bg-black/65">
      <section aria-label="Label calendar" className="flex max-h-[90vh] flex-col">
        <header className="flex shrink-0 items-center justify-between border-b border-surface-3 px-5 py-4">
          <div><h2 className="text-base font-semibold">Label calendar</h2><p className="mt-1 text-xs text-zinc-400">{connected ? `${calendarName ?? "Hermes Record Label"} · Google Calendar connected` : "Local activity · Google Calendar not connected"}</p></div>
          <button autoFocus onClick={onClose} className="btn-ghost px-3 py-2 text-sm" aria-label="Close calendar">Close</button>
        </header>
        <div className="grid min-h-0 grid-cols-1 overflow-auto md:grid-cols-[minmax(0,1fr)_245px]">
          <div className="p-4">
            <div className="mb-3 flex items-center gap-2"><h3 className="mr-auto text-sm font-semibold">{month.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</h3><button onClick={today} className="btn-ghost px-2 py-1 text-xs">Today</button><button onClick={() => moveMonth(-1)} className="btn-ghost px-2 py-1" aria-label="Previous month">‹</button><button onClick={() => moveMonth(1)} className="btn-ghost px-2 py-1" aria-label="Next month">›</button></div>
            {activityMonths.length > 0 && <label className="mb-2 flex items-center gap-2 text-[11px] text-zinc-400"><span>Jump to activity</span><select aria-label="Jump to activity month" value={activityMonths.includes(dayKey(month).slice(0, 7)) ? dayKey(month).slice(0, 7) : ""} onChange={(event) => jumpMonth(event.target.value)} className="min-w-0 flex-1 rounded-md border border-surface-3 bg-surface-0 px-2 py-1 text-xs text-zinc-200"><option value="">Choose month</option>{activityMonths.map((key) => <option key={key} value={key}>{new Date(`${key}-01T12:00:00`).toLocaleDateString(undefined, { month: "long", year: "numeric" })}</option>)}</select></label>}
            <div className="grid grid-cols-7 gap-1">{["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((day) => <div key={day} className="py-1 text-center text-[10px] font-medium text-zinc-500">{day}</div>)}
              {dates.map((date) => {
                const key = dayKey(date), entries = byDay.get(key) ?? [], current = date.getMonth() === month.getMonth();
                return <button key={key} type="button" aria-pressed={selected === key} aria-label={`${date.toLocaleDateString()}, ${entries.length} events`} onClick={() => { setSelected(key); if (!current) setMonth(date); }} className={`min-h-[48px] rounded-lg border p-1 text-left transition-colors ${selected === key ? "border-label-500 bg-label-500/10" : "border-surface-3 hover:border-zinc-500"} ${current ? "text-zinc-200" : "text-zinc-600"}`}>
                  <span className={`text-xs ${key === dayKey(new Date()) ? "font-bold text-label-400" : ""}`}>{date.getDate()}</span>
                  {entries.length > 0 && <div className="mt-1 flex items-center gap-1"><span className={`h-1.5 w-1.5 rounded-full ${KIND_DOTS[entries[0].kind] ?? "bg-zinc-400"}`} /><span className="text-[10px] text-zinc-400">{entries.length}</span></div>}
                </button>;
              })}
            </div>
          </div>
          <aside aria-label="Selected day events" className="border-t border-surface-3 bg-surface-0/35 p-4 md:border-l md:border-t-0">
            <h3 className="mb-3 text-sm font-semibold">{new Date(`${selected}T12:00:00`).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}</h3>
            {loading ? <p className="text-xs text-zinc-400">Loading activity…</p> : error ? <p className="text-xs text-red-300">{error}</p> : dayEvents.length === 0 ? <p className="text-xs text-zinc-500">No activity recorded.</p> : <div className="space-y-2">{dayEvents.map((event) => <article key={event.id} className="rounded-lg border border-surface-3 bg-surface-1 p-2.5"><div className="flex items-center gap-1.5 text-[10px] text-zinc-400"><span className={`h-1.5 w-1.5 rounded-full ${KIND_DOTS[event.kind] ?? "bg-zinc-400"}`} />{KIND_LABELS[event.kind] ?? event.kind}{event.date.includes("T") && <span className="ml-auto">{new Date(event.date).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}</span>}</div><h4 className="mt-1 break-words text-xs font-semibold text-zinc-200">{event.title}</h4>{event.detail && <p className="mt-1 break-words text-[11px] leading-relaxed text-zinc-400">{event.detail}</p>}</article>)}</div>}
          </aside>
        </div>
      </section>
    </dialog>
  );
}
