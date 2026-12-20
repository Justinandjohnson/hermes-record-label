import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { getDallasAnalytics, type DallasAnalytics, type DallasCount } from "../lib/hermes-bridge";

const number = new Intl.NumberFormat();
const count = (value: number | undefined | null) => value == null ? "—" : number.format(value);

function duration(minutes: number | null | undefined) {
  if (minutes == null) return "—";
  const rounded = Math.round(minutes);
  return rounded >= 60 ? `${Math.floor(rounded / 60)}h ${rounded % 60}m` : `${rounded}m`;
}

function liveDuration(seconds: number) {
  const total = Math.floor(seconds);
  if (total < 60) return `${total}s`;
  const minutes = Math.floor(total / 60);
  return minutes < 60 ? `${minutes}m ${total % 60}s` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function dateLabel(value: string | null | undefined) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function Card({ title, source, children }: { title: string; source?: string; children: ReactNode }) {
  return (
    <section className="min-w-0 rounded-xl border border-surface-3 bg-surface-1 p-4">
      <h2 className="text-sm font-semibold text-zinc-100">{title}</h2>
      {source && <p className="mt-1 text-xs leading-relaxed text-zinc-400">{source}</p>}
      <div className="mt-4">{children}</div>
    </section>
  );
}

function Metric({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-surface-3 bg-surface-1 p-4">
      <p className="text-xs font-medium text-zinc-400">{label}</p>
      <p className="mt-2 text-3xl font-semibold tracking-tight tabular-nums text-label-400">{value}</p>
      <p className="mt-2 text-xs leading-relaxed text-zinc-400">{detail}</p>
    </div>
  );
}

function RankedBars({ values, limit = 6 }: { values: DallasCount[] | undefined; limit?: number }) {
  const entries = [...(values ?? [])].filter((entry) => entry.count > 0).sort((a, b) => b.count - a.count).slice(0, limit);
  if (!entries.length) return <p className="text-xs text-zinc-500">No matching metadata yet.</p>;
  const peak = entries[0].count;
  return (
    <ul className="space-y-2.5">
      {entries.map(({ label, count: value }) => (
        <li key={label} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1.5">
          <span className="break-words text-xs text-zinc-300">{label}</span>
          <span className="text-xs tabular-nums text-zinc-400">{count(value)}</span>
          <div className="col-span-2 h-1.5 overflow-hidden rounded-full bg-surface-3" aria-hidden="true">
            <div className="h-full rounded-full bg-label-500/80" style={{ width: `${value / peak * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

function ActivityChart({ values, title, labels = false, unit = "saves" }: { values: DallasCount[]; title: string; labels?: boolean; unit?: "saves" | "seconds" }) {
  const total = values.reduce((sum, entry) => sum + entry.count, 0);
  const peak = Math.max(1, ...values.map((entry) => entry.count));
  if (!total) return <p className="text-xs text-zinc-500">No dated activity in this view.</p>;
  return (
    <figure aria-label={title}>
      <figcaption className="mb-2 flex justify-between text-xs text-zinc-400"><span>{title}</span><span>{unit === "seconds" ? liveDuration(total) : `${count(total)} saves`}</span></figcaption>
      <div className="flex h-24 items-end gap-1 border-b border-surface-3" role="img" aria-label={values.map(({ label, count: value }) => `${label}: ${value}`).join(", ")}>
        {values.map(({ label, count: value }) => (
          <div key={label} title={`${label}: ${unit === "seconds" ? liveDuration(value) : `${count(value)} saves`}`} className="group flex h-full min-w-0 flex-1 items-end justify-center">
            <div className="w-full rounded-t bg-amber-500/75 group-hover:bg-amber-300" style={{ height: `${value / peak * 100}%`, minHeight: value ? 2 : 0 }} />
          </div>
        ))}
      </div>
      {labels && <div className="mt-2 flex justify-between gap-1 text-[10px] text-zinc-500">{values.map(({ label }) => <span key={label} className="truncate" title={label}>{label}</span>)}</div>}
      {!labels && <div className="mt-2 flex justify-between text-[10px] text-zinc-500"><span>{values[0]?.label}</span><span>{values[values.length - 1]?.label}</span></div>}
    </figure>
  );
}

const weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const hourLabel = (hour: number) => `${hour % 12 || 12}${hour < 12 ? " AM" : " PM"}`;
const dateKey = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const heatColor = (value: number, peak: number) => value ? `rgba(251, 191, 36, ${0.22 + 0.78 * Math.sqrt(value / Math.max(1, peak))})` : "#27272a";

function WorkHoursHeatmap({ values = [] }: { values?: number[][] }) {
  const peak = Math.max(1, ...values.flat());
  return <figure aria-label="Saves by weekday and local time">
    <div className="overflow-x-auto pb-1"><div className="min-w-[620px]">
      <div className="grid items-center gap-1 text-[10px] text-zinc-400" style={{ gridTemplateColumns: "36px repeat(24, minmax(0, 1fr))" }}>
        <span />{Array.from({ length: 24 }, (_, hour) => <span key={hour} className="whitespace-nowrap">{hour % 4 === 0 ? hourLabel(hour) : ""}</span>)}
        {weekdays.flatMap((day, dayIndex) => [<span key={day} className="text-xs">{day}</span>, ...Array.from({length: 24}, (_, hour) => {
          const value = values[dayIndex]?.[hour] ?? 0;
          return <div key={`${day}-${hour}`} className="aspect-square min-h-4 rounded-[3px] hover:ring-1 hover:ring-white" title={`${day} ${hourLabel(hour)}: ${value} saves`} aria-label={`${day} ${hourLabel(hour)}: ${value} saves`} style={{ backgroundColor: heatColor(value, peak) }} />;
        })])}
      </div>
    </div></div>
    <figcaption className="mt-3 flex justify-end gap-1.5 text-xs text-zinc-400"><span>Fewer</span>{[0,.15,.35,.65,1].map((v) => <span key={v} className="h-3 w-3 rounded-sm" style={{backgroundColor: heatColor(v, 1)}} />)}<span>More saves</span></figcaption>
  </figure>;
}

function ActivityCalendar({ records = [] }: { records?: NonNullable<DallasAnalytics["activity"]["by_date"]> }) {
  const periodYears = Array.from(new Set(records.map(({ date }) => Number(date.slice(0,4))))).sort((a,b) => b-a);
  const [year, setYear] = useState(periodYears[0] ?? new Date().getFullYear());
  const [selected, setSelected] = useState<string|null>(null);
  const byDate = new Map(records.map(record => [record.date, record]));
  const peak = Math.max(1,...records.map(record => record.count));
  const start = new Date(year,0,1);
  const days = (new Date(year+1,0,1).getTime()-start.getTime()) / 86400000;
  const offset = (start.getDay()+6)%7;
  const cells = Array.from({length: Math.ceil((Math.round(days)+offset)/7)*7},(_, index) => {
    const date = new Date(year,0,index-offset+1);
    return date.getFullYear() === year ? date : null;
  });
  const selectedRecord = selected ? byDate.get(selected) : undefined;
  return <div>
    <div className="mb-3 flex items-center justify-between gap-3"><select aria-label="Activity calendar year" value={year} onChange={event=>{setYear(Number(event.target.value));setSelected(null);}} className="rounded-md border border-surface-3 bg-surface-2 px-3 py-1.5 text-sm text-zinc-100">{(periodYears.length ? periodYears : [year]).map(value=><option key={value}>{value}</option>)}</select><span className="text-xs text-zinc-400">Select a day</span></div>
    <div className="overflow-x-auto pb-1"><div className="min-w-[660px]">
      <div className="mb-1 grid gap-0.5 pl-9 text-[9px] text-zinc-400" style={{gridTemplateColumns:`repeat(${cells.length/7},minmax(0,1fr))`}}>{Array.from({length:cells.length/7},(_,week)=>{const dates=cells.slice(week*7,week*7+7).filter(Boolean) as Date[];const first=dates.find(date=>date.getDate()===1);return <span key={week} className="whitespace-nowrap">{first?.toLocaleDateString(undefined,{month:"short"})}</span>;})}</div>
      <div className="flex items-stretch gap-1"><div className="grid w-8 grid-rows-7 text-[10px] leading-tight text-zinc-400">{weekdays.map(day=><span key={day}>{day}</span>)}</div><div className="grid flex-1 grid-flow-col grid-rows-7 gap-0.5" style={{gridTemplateColumns:`repeat(${cells.length/7},minmax(0,1fr))`}}>{cells.map((date,index)=>{if(!date)return <span key={index}/>;const key=dateKey(date);const value=byDate.get(key)?.count??0;return <button key={key} type="button" aria-label={`${key}: ${value} saves`} aria-pressed={selected===key} title={`${key}: ${value} saves`} onClick={()=>setSelected(key)} className={`aspect-square rounded-[2px] ${selected===key?"ring-1 ring-white":"hover:ring-1 hover:ring-zinc-400"}`} style={{backgroundColor:heatColor(value,peak)}}/>;})}</div></div>
    </div></div>
    {selected&&<div className="mt-3 rounded-md border border-surface-3 bg-surface-2 p-3"><div className="flex justify-between text-sm text-zinc-200"><span>{selected}</span><span>{selectedRecord?.count??0} saves</span></div>{selectedRecord?.projects.map(project=><div key={project.label} className="mt-2 flex justify-between text-xs text-zinc-400"><span>{project.label}</span><span>{project.count}</span></div>)}</div>}
  </div>;
}

function AppData({ data }: { data: DallasAnalytics }) {
  const { coverage, overview, activity, sound, forecast, live_work } = data;
  const initialDate = dateLabel(coverage.earliest_backup);
  const lastDate = dateLabel(coverage.latest_backup);
  const indexedDate = dateLabel(coverage.latest_indexed_at);
  const parseRatio = coverage.inventory_files ? Math.min(1, coverage.parsed_files / coverage.inventory_files) : 0;

  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="Project inventory" value={count(coverage.inventory_projects)} detail={`${count(coverage.inventory_files)} Ableton files, including versions and backups`} />
        <Metric label="Days with save evidence" value={count(overview.active_days)} detail={`${count(overview.historical_backups)} historical backups · ${count(overview.observed_saves)} observed new saves`} />
        <Metric label="Tracked exports" value={count(overview.unique_exports)} detail={`${count(overview.label_tracks)} catalog tracks · ${count(overview.reviewed_tracks)} reviewed`} />
        <Metric label="Inferred work windows" value={duration(overview.estimated_session_minutes)} detail="Summed elapsed save windows, including possible idle time and overlap" />
      </div>

      <Card title="When you create" source="Dated Ableton saves · local time">
        <WorkHoursHeatmap values={activity.weekday_hours} />
      </Card>
      <Card title="Live Ableton work" source={live_work?.evidence ?? "Live activity readings are not available yet."}>
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <p className="text-2xl font-semibold tabular-nums text-label-400">{live_work ? liveDuration(live_work.total_seconds) : "—"}</p>
          <p className="text-xs text-zinc-400">{live_work?.tracking ? "Recent activity detected" : "No recent activity detected"}</p>
        </div>
        {live_work?.projects.length ? (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-surface-3 text-xs text-zinc-400"><tr><th className="py-2 font-medium">Project / song</th><th className="py-2 text-right font-medium">Recorded active time</th><th className="py-2 text-right font-medium">Playback</th></tr></thead>
            <tbody>{live_work.projects.map((project) => <tr key={project.project_id} className="border-b border-surface-3"><td className="py-2 text-zinc-200">{project.project_name}</td><td className="py-2 text-right tabular-nums text-zinc-200">{liveDuration(project.active_seconds)}</td><td className="py-2 text-right tabular-nums text-zinc-200">{project.playback_available ? liveDuration(project.playback_seconds) : "Unavailable"}</td></tr>)}</tbody>
          </table>
        ) : <p className="text-xs text-zinc-400">Open an identified Ableton project and work in Live to start recording time.</p>}
        {live_work?.last_observed_at && <p className="mt-3 text-xs text-zinc-400">Last observed: {new Date(live_work.last_observed_at).toLocaleString()}</p>}
        {Boolean(live_work?.total_seconds) && <div className="mt-4"><ActivityChart values={(live_work?.by_hour ?? []).map(({label,count})=>({label:hourLabel(Number(label.slice(0,2))),count}))} title="Recorded active time by local hour" unit="seconds" /></div>}
      </Card>
      <div className="grid gap-3 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <Card title="Creative calendar" source="Historical save evidence and new observed saves"><ActivityCalendar records={activity.by_date} /></Card>
        <Card title="Monthly activity"><ActivityChart values={activity.by_month} title="Saves per month" /></Card>
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
          <Card title="Time of day"><ActivityChart values={activity.by_hour.map(({label,count})=>({label:hourLabel(Number(label.slice(0,2))),count}))} title="Saves by local time" /></Card>
          <Card title="Likely creative windows" source={`${count(forecast.sample_count)} session samples · historical pattern, not a promise of future activity`}>
            <p className="text-xs leading-relaxed text-zinc-400">{forecast.reason}</p>
            {forecast.available && <ul className="mt-3 space-y-2">{forecast.windows.map((window) => <li key={`${window.weekday}-${window.hour}`} className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-surface-2 px-3 py-2 text-sm"><span className="font-medium text-zinc-200">{window.weekday}, {String(window.hour).padStart(2, "0")}:00</span><span className="text-xs text-zinc-400">{count(window.sessions)} sessions · {Math.round(window.share * 100)}%</span></li>)}</ul>}
            {forecast.validation_accuracy !== null && <p className="mt-2 text-xs text-zinc-500">Held-out validation: {Math.round(forecast.validation_accuracy * 100)}%</p>}
          </Card>
      </div>

      <section className="space-y-3" aria-label="Creative profile">
        <div><h2 className="text-base font-semibold text-zinc-100">Creative profile</h2><p className="mt-1 text-xs text-zinc-400">Project settings, audio measurements and AI listening tags are shown separately.</p></div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          <Card title="Project tempos" source="Latest usable Ableton snapshot per project"><RankedBars values={sound.tempos} /></Card>
          <Card title="Project keys" source="Latest usable Ableton snapshot per project"><RankedBars values={sound.keys} /></Card>
          <Card title="Plugins" source="Latest usable Ableton snapshot per project"><RankedBars values={sound.plugins} /></Card>
          <Card title="Track types" source="Track occurrences in latest usable project snapshots"><RankedBars values={sound.track_types} /></Card>
          <Card title="Clip types" source="Clip occurrences in latest usable project snapshots"><RankedBars values={sound.clip_types} /></Card>
          <Card title="Time signatures" source="Latest usable Ableton snapshot per project"><RankedBars values={sound.time_signatures} /></Card>
          <Card title="Measured audio tempos" source={`${count(coverage.audio_feature_tracks)} tracks with measured audio features`}><RankedBars values={sound.measured_audio_tempos} /></Card>
          <Card title="Measured audio keys" source={`${count(coverage.audio_feature_tracks)} tracks with measured audio features`}><RankedBars values={sound.measured_audio_keys} /></Card>
          <Card title="Genres and instruments" source={`${count(coverage.audio_analysis_tracks)} tracks with AI listening analysis`}>
            <h3 className="mb-2 text-xs text-zinc-400">Genres</h3><RankedBars values={sound.genres} limit={4} />
            <h3 className="mb-2 mt-4 text-xs text-zinc-400">Instruments</h3><RankedBars values={sound.instruments} limit={4} />
          </Card>
        </div>
      </section>

      <section className="grid gap-3 lg:grid-cols-2" aria-label="Label outcomes">
        <Card title="Catalog progress" source="Current track states in Hermes"><RankedBars values={sound.states} /></Card>
        <Card title="Latest review outcomes" source="One current Roundtable verdict per reviewed track"><RankedBars values={sound.verdicts} /></Card>
      </section>

      <Card title="Data coverage" source="Inventory is a file count, not evidence of individual work sessions. All analytics remain within this Hermes installation.">
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <p className="text-xs font-semibold text-zinc-300">Parsed files: {count(coverage.parsed_files)} / {count(coverage.inventory_files)}</p>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-surface-3" role="progressbar" aria-label="Project parsing coverage" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(parseRatio * 100)}><div className="h-full rounded-full bg-label-500" style={{ width: `${parseRatio * 100}%` }} /></div>
            <p className="mt-2 text-xs text-zinc-400">{count(coverage.partial_files)} partial · {count(coverage.unreadable_files)} unreadable · {count(coverage.main_files)} main files · {count(coverage.dated_backup_files)} dated backups</p>
            <p className="mt-1 text-xs text-zinc-400">{count(coverage.historical_inferred_sessions)} historical inferred windows · {count(coverage.inferred_sessions)} tracked session records</p>
            {indexedDate && <p className="mt-2 text-xs text-zinc-400">Last indexed: {indexedDate}</p>}
            {initialDate && lastDate && <p className="mt-1 text-xs text-zinc-400">Backup evidence: {initialDate} – {lastDate}</p>}
          </div>
          <ul className="space-y-1.5 text-xs leading-relaxed text-zinc-400">{coverage.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>
        </div>
      </Card>
    </>
  );
}

export default function Dallas() {
  const [data, setData] = useState<DallasAnalytics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async (foreground = true) => {
    if (foreground) setLoading(true);
    setError(null);
    try { setData(await getDallasAnalytics()); }
    catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(false); }, 30_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-surface-0">
      <div className="mx-auto max-w-[1500px] space-y-4 p-4 sm:p-6">
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-surface-3 pb-4">
          <div><h1 className="text-2xl font-semibold tracking-tight text-zinc-100">My Data Board</h1><p className="mt-1 text-sm text-zinc-400">Your music-making history and creative patterns.</p></div>
          <button type="button" className="btn-ghost text-xs px-3 py-2" disabled={loading} onClick={() => void refresh()}>{loading ? "Refreshing…" : "Refresh"}</button>
        </header>
        {error && <p role="alert" className="rounded-lg border border-red-900 bg-red-950/30 p-4 text-sm text-red-300">Could not load My Data Board. {error}</p>}
        {loading && !data && <p role="status" className="p-4 text-sm text-zinc-400">Loading your music-making analytics…</p>}
        {data && <AppData data={data} />}
      </div>
    </div>
  );
}
