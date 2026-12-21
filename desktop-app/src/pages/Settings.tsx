import { useState, useEffect, type ReactNode } from "react";
import { useSettings } from "../hooks/useHermesDB";
import {
  getCalendarStatus,
  getProviderKeyStatus,
  saveProviderKeys,
  type AIProviderKey,
  type ProviderKeyStatus,
  configureCalendarClient,
  configureComposioCalendar,
  connectCalendar,
  disconnectCalendar,
  type CalendarStatus,
  type CalendarProvider,
  getDataDir,
  getDbPath,
  getVoiceLibrary,
  getVoiceStatus,
  isTauri,
  type AppSettings,
  type FishVoice,
  type VoiceStatus,
} from "../lib/hermes-bridge";

const AGENT_VOICE_ROWS: { key: string; label: string }[] = [
  { key: "manager", label: "Dez (Manager)" },
  { key: "a_and_r", label: "Ravi (A&R)" },
  { key: "kallman", label: "Kallman" },
  { key: "janick", label: "Janick" },
  { key: "rhone", label: "Rhone" },
  { key: "rubin", label: "Rubin" },
  { key: "creative_director", label: "Maren (Creative)" },
  { key: "bandcamp", label: "Bandcamp" },
  { key: "intake", label: "Intake" },
  { key: "system", label: "System" },
];

const DAYS = [
  { key: "monday", label: "Mon" },
  { key: "tuesday", label: "Tue" },
  { key: "wednesday", label: "Wed" },
  { key: "thursday", label: "Thu" },
  { key: "friday", label: "Fri" },
  { key: "saturday", label: "Sat" },
  { key: "sunday", label: "Sun" },
];

function SectionHeading({ children }: { children: ReactNode }) {
  return (
    <h2 className="text-xs font-semibold text-zinc-500 uppercase tracking-widest mb-3">
      {children}
    </h2>
  );
}

function InputField({
  label,
  value,
  onChange,
  placeholder,
  helper,
  type = "text",
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  helper?: string;
  type?: string;
}) {
  return (
    <div>
      <label className="block text-sm font-medium text-zinc-300 mb-1">{label}</label>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="w-full bg-surface-2 border border-surface-3 rounded-lg px-3 py-2 text-sm text-zinc-200 placeholder-zinc-600 focus:outline-none focus:border-label-500 transition-colors"
      />
      {helper && <p className="text-[11px] text-zinc-600 mt-1">{helper}</p>}
    </div>
  );
}

function Toggle({ enabled, onChange }: { enabled: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      onClick={() => onChange(!enabled)}
      className={`w-12 h-7 rounded-full transition-colors relative shrink-0 ${
        enabled ? "bg-label-500" : "bg-surface-3"
      }`}
      role="switch"
      aria-checked={enabled}
    >
      <div
        className={`w-5 h-5 bg-white rounded-full absolute top-1 transition-transform shadow-sm ${
          enabled ? "translate-x-6" : "translate-x-1"
        }`}
      />
    </button>
  );
}

function CalendarConnection() {
  const [status, setStatus] = useState<CalendarStatus | null>(null);
  const [provider, setProvider] = useState<CalendarProvider>("composio");
  const [composioKey, setComposioKey] = useState("");
  const [composioConfigId, setComposioConfigId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    async function update() {
      try {
        const result = await getCalendarStatus();
        if (active) setStatus(result);
      } catch {
        if (active) setError("Calendar settings are unavailable. Start the Hermes local API.");
      }
    }
    void update();
    const timer = window.setInterval(update, 2500);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  async function act(action: () => Promise<CalendarStatus>) {
    setBusy(true);
    setError("");
    try { setStatus(await action()); }
    catch { setError("Calendar setup could not be completed. Check the selected provider configuration and try again on the Hermes host."); }
    finally { setBusy(false); }
  }
  return (
    <section>
      <SectionHeading>Google Calendar</SectionHeading>
      <div className="card space-y-3">
        <p className="text-sm text-zinc-300">Connect your own Google account to create a dedicated calendar for songs and release milestones.</p>
        <p role="status" className="text-xs text-zinc-400">{status?.connected ? `Connected: ${status.calendar_name} via ${status.provider === "composio" ? "Composio" : "Google"}` : status?.connecting ? "Waiting for Google consent in your browser…" : "Not connected"}</p>
        {!status?.connected && !status?.connecting && <>
          <div className="grid grid-cols-2 gap-2" role="group" aria-label="Calendar connection provider">
            {([['composio', 'Composio managed'], ['google', 'Direct Google OAuth']] as const).map(([value, label]) => (
              <button key={value} type="button" aria-pressed={provider === value} disabled={busy} onClick={() => setProvider(value)} className={`rounded-lg border px-3 py-2 text-sm text-left ${provider === value ? 'border-label-500 text-label-400' : 'border-surface-3 text-zinc-300'}`}>{label}</button>
            ))}
          </div>
          {provider === "composio" ? <>
            <p className="text-xs text-zinc-400">Composio manages the Google consent flow. Your connection belongs to this Hermes installation.</p>
            <p className="text-xs text-zinc-400">Use your own Composio project. Create a managed Google Calendar OAuth configuration there, then enter its configuration ID and your project's API key. Hermes saves the credentials privately on this installation.</p>
            <a className="text-xs text-label-400 underline" href="https://docs.composio.dev/toolkits/googlecalendar" target="_blank" rel="noreferrer">Composio Calendar setup</a>
            <form className="space-y-2" onSubmit={(event) => {
              event.preventDefault();
              void act(async () => {
                const result = await configureComposioCalendar(composioKey.trim(), composioConfigId.trim());
                setComposioKey("");
                setComposioConfigId("");
                return result;
              });
            }}>
              <label className="block text-xs text-zinc-300">Composio API key
                <input type="password" autoComplete="off" value={composioKey} onChange={(event) => setComposioKey(event.target.value)} disabled={busy} placeholder={status?.composio_configured ? "Replace saved key" : "Enter your project's API key"} className="mt-1 block w-full rounded-lg border border-surface-3 bg-surface-1 px-3 py-2 text-sm text-zinc-100" />
              </label>
              <label className="block text-xs text-zinc-300">Google Calendar auth configuration ID
                <input type="text" autoComplete="off" value={composioConfigId} onChange={(event) => setComposioConfigId(event.target.value)} disabled={busy} placeholder="ac_…" className="mt-1 block w-full rounded-lg border border-surface-3 bg-surface-1 px-3 py-2 text-sm text-zinc-100" />
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <button type="submit" disabled={busy || !composioKey.trim() || !composioConfigId.trim()} className="rounded-lg border border-surface-3 px-3 py-2 text-sm text-zinc-300 disabled:opacity-50">Save Composio configuration</button>
                {status?.composio_configured && <span className="text-xs text-zinc-400">Configuration saved</span>}
              </div>
            </form>
          </> : <>
          <p className="text-xs text-zinc-400">Enable the Google Calendar API in Google Cloud, create a Desktop OAuth client, and choose its downloaded JSON file. Hermes stores the credentials locally.</p>
          <a className="text-xs text-label-400 underline" href="https://developers.google.com/workspace/calendar/api/quickstart/python#authorize_credentials_for_a_desktop_application" target="_blank" rel="noreferrer">Google setup instructions</a>
          <input aria-label={status?.client_configured ? "Replace Google Desktop OAuth client JSON" : "Google Desktop OAuth client JSON"} type="file" accept="application/json,.json" disabled={busy} className="block text-xs text-zinc-300" onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void act(async () => configureCalendarClient(JSON.parse(await file.text())));
          }} />
          </>}
        </>}
        {status && !status.connected && <button disabled={busy || status.connecting || (provider === "composio" ? !status.composio_configured : !status.client_configured)} onClick={() => void act(() => connectCalendar(provider))} className="rounded-lg bg-label-500 px-3 py-2 text-sm text-black disabled:opacity-50">{provider === "composio" ? "Connect Google via Composio" : "Connect Google and create calendar"}</button>}
        {status?.connected && <button disabled={busy} onClick={() => void act(disconnectCalendar)} className="rounded-lg border border-surface-3 px-3 py-2 text-sm text-zinc-300">Disconnect Google</button>}
        {(error || status?.error) && <p role="alert" className="text-xs text-red-400">{error || status?.error}</p>}
      </div>
    </section>
  );
}

const AI_SERVICES: { key: AIProviderKey; label: string; purpose: string; url: string }[] = [
  { key: "OPENROUTER_API_KEY", label: "OpenRouter", purpose: "Required to review your own tracks", url: "https://openrouter.ai/keys" },
  { key: "ELEVENLABS_API_KEY", label: "ElevenLabs", purpose: "Optional voice playback and microphone transcription", url: "https://elevenlabs.io/app/settings/api-keys" },
  { key: "FISH_API_KEY", label: "Fish Audio", purpose: "Optional cloud voice provider", url: "https://fish.audio/" },
];

function ProviderSetup() {
  const [status, setStatus] = useState<ProviderKeyStatus | null>(null);
  const [draft, setDraft] = useState<Partial<Record<AIProviderKey, string>>>({});
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { getProviderKeyStatus().then(setStatus).catch(() => setMessage("API key settings are unavailable.")); }, []);
  async function save() {
    const values = Object.fromEntries(Object.entries(draft).filter(([,value]) => value.trim()));
    setSaving(true);
    try {
      setStatus(await saveProviderKeys(values));
      setDraft({});
      setMessage("Keys saved locally. Restart Hermes to activate changes.");
    } catch {
      setMessage("Could not save keys. Check that Hermes is running locally and keys contain no spaces.");
    } finally { setSaving(false); }
  }
  return <section>
    <SectionHeading>Connect your AI services</SectionHeading>
    <div className="card space-y-4">
      <p className="text-xs text-zinc-400">Explore the included example reviews, then connect your own OpenRouter account to review songs using Drop track. Keys are stored privately on this computer and never shown again.</p>
      {AI_SERVICES.map(service => <div key={service.key} className="space-y-1.5">
        <div className="flex items-center justify-between"><label htmlFor={service.key} className="text-sm text-zinc-200">{service.label}</label><span className="text-xs text-zinc-400">{status ? status[service.key] ? "Configured" : "Not configured" : "Checking…"}</span></div>
        <input id={service.key} type="password" autoComplete="off" className="w-full rounded-lg border border-surface-3 bg-surface-2 px-3 py-2 text-sm text-zinc-100" placeholder={status?.[service.key] ? "Enter a replacement key" : "Paste your API key"} value={draft[service.key] ?? ""} onChange={event => setDraft(previous => ({ ...previous, [service.key]: event.target.value }))} />
        <p className="text-xs text-zinc-500">{service.purpose} · <a className="text-amber-400" href={service.url} target="_blank" rel="noreferrer">Get a key</a></p>
      </div>)}
      <button type="button" className="btn-primary" disabled={saving || !Object.values(draft).some(value => value.trim())} onClick={() => void save()}>{saving ? "Saving…" : "Save API keys"}</button>
      {message && <p role="status" className="text-sm text-zinc-300">{message}</p>}
      <p className="text-xs text-zinc-500">Calendar connection uses its own account configuration below. Other integrations can use the optional settings in .env.example.</p>
    </div>
  </section>;
}

export default function Settings() {
  const { settings, saveSettings, loading } = useSettings();

  // Local draft state — synced from settings once loaded
  const [abletonProjectFolder, setAbletonProjectFolder] = useState("");
  const [abletonExportFolder, setAbletonExportFolder] = useState("");
  const [artistName, setArtistName] = useState("");
  const [artistPhone, setArtistPhone] = useState("");
  const [dnd, setDnd] = useState(false);
  const [quietStart, setQuietStart] = useState("22:00");
  const [quietEnd, setQuietEnd] = useState("09:00");
  const [quietDays, setQuietDays] = useState<string[]>([]);
  const [remoteUrl, setRemoteUrl] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [voiceProvider, setVoiceProvider] = useState<AppSettings["voice_provider"]>("elevenlabs");
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatus | null>(null);
  const [fishVoiceMap, setFishVoiceMap] = useState<Record<string, string>>({});
  const [voiceLibrary, setVoiceLibrary] = useState<FishVoice[] | null>(null);

  const [dataDir, setDataDir] = useState<string | null>(null);
  const [dbPath, setDbPath] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");

  // Sync from loaded settings
  useEffect(() => {
    if (!loading) {
      setAbletonProjectFolder(settings.ableton_project_folder);
      setAbletonExportFolder(settings.ableton_export_folder);
      setArtistName(settings.artist_name);
      setArtistPhone(settings.artist_phone);
      setDnd(settings.dnd_enabled);
      setQuietStart(settings.quiet_hours_start);
      setQuietEnd(settings.quiet_hours_end);
      setQuietDays(settings.quiet_days);
      setRemoteUrl(settings.remote_url ?? "");
      setApiToken(settings.api_token ?? "");
      setVoiceProvider(settings.voice_provider ?? "elevenlabs");
      setFishVoiceMap(settings.fish_voice_map ?? {});
    }
  }, [loading, settings]);

  // Poll voice backend status + load the Fish voice library once
  useEffect(() => {
    let cancelled = false;
    const load = () =>
      getVoiceStatus()
        .then((s) => !cancelled && setVoiceStatus(s))
        .catch(() => !cancelled && setVoiceStatus(null));
    load();
    const timer = window.setInterval(load, 5000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  // The optional cloud library requires its own configured Fish key.
  useEffect(() => {
    if (!voiceStatus?.cloud_key_set) { setVoiceLibrary([]); return; }
    let cancelled = false;
    getVoiceLibrary()
      .then((voices) => !cancelled && setVoiceLibrary(voices))
      .catch(() => !cancelled && setVoiceLibrary([]));
    return () => { cancelled = true; };
  }, [voiceStatus?.cloud_key_set]);

  // Load diagnostics paths
  useEffect(() => {
    getDataDir()
      .then(setDataDir)
      .catch(() => setDataDir("unavailable"));
    getDbPath()
      .then(setDbPath)
      .catch(() => setDbPath("unavailable"));
  }, []);

  const toggleDay = (day: string) =>
    setQuietDays((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day],
    );

  const handleSave = async () => {
    setSaveState("saving");
    try {
      await saveSettings({
        ableton_project_folder: abletonProjectFolder,
        ableton_export_folder: abletonExportFolder,
        artist_name: artistName,
        artist_phone: artistPhone,
        quiet_hours_start: quietStart,
        quiet_hours_end: quietEnd,
        quiet_days: quietDays,
        dnd_enabled: dnd,
        voice_provider: voiceProvider,
        fish_voice_map: fishVoiceMap,
        remote_url: remoteUrl,
        api_token: apiToken,
      });
      setSaveState("saved");
      setTimeout(() => setSaveState("idle"), 2500);
    } catch (err) {
      console.error("Failed to save settings:", err);
      setSaveState("error");
      setTimeout(() => setSaveState("idle"), 3000);
    }
  };

  if (loading) {
    return (
      <div className="p-8 max-w-xl">
        <div className="animate-pulse space-y-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-12 bg-surface-1 rounded-xl" />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="p-6 max-w-xl pb-24">
      <h1 className="text-2xl font-bold text-zinc-100 mb-8">Settings</h1>

      <div className="space-y-8">
        <ProviderSetup />
        <CalendarConnection />
        {/* ── Music Intake ──────────────────────────────────── */}
        <section>
          <SectionHeading>Music Intake</SectionHeading>
          <div className="card space-y-5">

            {/* Flow diagram */}
            <div className="flex items-center gap-2 text-xs text-zinc-500 flex-wrap">
              <span className="bg-surface-2 border border-surface-3 rounded-lg px-3 py-1.5 font-mono text-zinc-300">Ableton folder</span>
              <span>→</span>
              <span className="bg-blue-950/40 border border-blue-800/40 rounded-lg px-3 py-1.5 text-blue-300">Local catalog</span>
              <span>→</span>
              <span className="bg-orange-950/40 border border-orange-800/40 rounded-lg px-3 py-1.5 text-orange-300">Label review</span>
            </div>
            <p className="text-[11px] text-zinc-600 -mt-2">
              Choose your Ableton render folder. New or changed audio files are registered in the local catalog and queued for label review.
            </p>

            {/* Ableton export folder — the watched folder */}
            <div>
              <label className="block text-sm font-medium text-zinc-300 mb-1">
                Ableton Export / Bounce Folder
              </label>
              <input
                type="text"
                value={abletonExportFolder}
                onChange={(e) => setAbletonExportFolder(e.target.value)}
                placeholder="/Users/you/Music/Ableton/Exports  or  ~/Desktop/Bounces"
                className="w-full bg-surface-2 border border-surface-3 rounded-lg px-3 py-2 text-sm text-zinc-200 placeholder-zinc-600 focus:outline-none focus:border-label-500 transition-colors font-mono text-xs"
              />
              <p className="text-[11px] text-zinc-600 mt-1">
                Paste the folder path where Ableton saves your exported/bounced tracks. Hermes watches audio files directly inside this folder.
              </p>
            </div>

            {/* Sync destinations — informational */}
            <div className="border-t border-surface-2 pt-4 space-y-2">
              <p className="text-xs text-zinc-500 font-medium">Optional cloud destinations</p>
              <div className="flex items-center gap-2 text-[11px] text-zinc-500">
                <span className="text-blue-400">🗂</span>
                <span className="font-mono text-zinc-400">Google Drive, when separately configured</span>
              </div>
              <div className="flex items-center gap-2 text-[11px] text-zinc-500">
                <span className="text-orange-400">☁</span>
                <span className="font-mono text-zinc-400">Backblaze B2 vault, when separately configured</span>
              </div>
            </div>

            {/* Ableton project folder — optional, for session context */}
            <div className="border-t border-surface-2 pt-4">
              <label className="block text-sm font-medium text-zinc-300 mb-1">
                Ableton Project Folder <span className="text-zinc-600 font-normal text-xs">(optional — for session tracking)</span>
              </label>
              <input
                type="text"
                value={abletonProjectFolder}
                onChange={(e) => setAbletonProjectFolder(e.target.value)}
                placeholder="/Users/you/Music/Ableton/Projects"
                className="w-full bg-surface-2 border border-surface-3 rounded-lg px-3 py-2 text-sm text-zinc-200 placeholder-zinc-600 focus:outline-none focus:border-label-500 transition-colors font-mono text-xs"
              />
            </div>
          </div>
        </section>

        {/* ── Agent Voices ───────────────────────────────────── */}
        <section>
          <SectionHeading>Agent Voices</SectionHeading>
          <div className="card space-y-4">
            <p className="text-[11px] text-zinc-500">
              Choose who reads the agents' lines out loud. Fish Local is optional and requires a separately installed local model and compatible GPU.
            </p>
            <div className="grid grid-cols-3 gap-2">
              {(
                [
                  {
                    key: "elevenlabs",
                    label: "ElevenLabs",
                    ready: voiceStatus?.elevenlabs_key_set ?? false,
                    note: "Current voices",
                  },
                  {
                    key: "fish-cloud",
                    label: "Fish Cloud",
                    ready: voiceStatus?.cloud_key_set ?? false,
                    note: "S2 quality, cheap",
                  },
                  {
                    key: "fish-local",
                    label: "Fish Local",
                    ready: voiceStatus?.local_ready ?? false,
                    note: "Offline, your GPU",
                  },
                ] as const
              ).map(({ key, label, ready, note }) => (
                <button
                  key={key}
                  onClick={() => setVoiceProvider(key)}
                  className={`rounded-xl border px-3 py-2.5 text-left transition-colors ${
                    voiceProvider === key
                      ? "border-label-500 bg-label-500/10"
                      : "border-surface-3 bg-surface-2 hover:border-surface-3/80"
                  }`}
                >
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`w-2 h-2 rounded-full shrink-0 ${
                        ready ? "bg-emerald-400" : "bg-zinc-600"
                      }`}
                    />
                    <span
                      className={`text-xs font-medium ${
                        voiceProvider === key ? "text-label-300" : "text-zinc-300"
                      }`}
                    >
                      {label}
                    </span>
                  </div>
                  <p className="text-[10px] text-zinc-600 mt-0.5">{note}</p>
                </button>
              ))}
            </div>
            {voiceStatus && (
              <p className="text-[11px] text-zinc-600">
                Local server {voiceStatus.local_ready ? "warm" : "not running"} ·{" "}
                {voiceStatus.gpu_vram_mb
                  ? `${Math.round(voiceStatus.gpu_vram_mb / 1024)} GB GPU detected`
                  : "no GPU detected"}
                {!voiceStatus.cloud_key_set && " · no FISH_API_KEY for cloud"}
              </p>
            )}

            <div className="border-t border-surface-2 pt-4">
              <div className="flex items-center justify-between mb-2">
                <label className="block text-xs text-zinc-500">
                  Agent voices on Fish (cloud) — pick one voice per agent, or leave on Fish
                  default
                </label>
                {voiceLibrary !== null && (
                  <span className="text-[10px] text-zinc-600">
                    {voiceLibrary.length} voices loaded
                  </span>
                )}
              </div>
              {voiceLibrary === null ? (
                <p className="text-[11px] text-zinc-600">Loading Fish voice library…</p>
              ) : voiceLibrary.length === 0 ? (
                <p className="text-[11px] text-zinc-600">
                  Voice library unavailable (needs FISH_API_KEY).
                </p>
              ) : (
                <div className="grid grid-cols-2 gap-2">
                  {AGENT_VOICE_ROWS.map(({ key, label }) => (
                    <div key={key} className="flex items-center gap-2">
                      <span className="w-28 shrink-0 truncate text-[11px] text-zinc-400">
                        {label}
                      </span>
                      <select
                        value={fishVoiceMap[key] ?? ""}
                        onChange={(e) =>
                          setFishVoiceMap((prev) => {
                            const next = { ...prev };
                            if (e.target.value) next[key] = e.target.value;
                            else delete next[key];
                            return next;
                          })
                        }
                        className="min-w-0 flex-1 bg-surface-2 border border-surface-3 rounded-lg px-2 py-1 text-[11px] text-zinc-300 focus:outline-none focus:border-label-500"
                      >
                        <option value="">Fish default</option>
                        {voiceLibrary.map((v) => (
                          <option key={v.id} value={v.id}>
                            {v.title.length > 34 ? `${v.title.slice(0, 34)}…` : v.title}
                          </option>
                        ))}
                      </select>
                    </div>
                  ))}
                </div>
              )}
              <p className="text-[11px] text-zinc-600 mt-2">
                Applies to new agent lines (existing lines keep their cached audio). Remember to
                save.
              </p>
            </div>
          </div>
        </section>

        {/* ── Artist Profile ────────────────────────────────── */}
        <section>
          <SectionHeading>Artist Profile</SectionHeading>
          <div className="card space-y-4">
            <InputField
              label="Artist Name"
              value={artistName}
              onChange={setArtistName}
              placeholder="Your artist name"
            />
            <InputField
              label="Phone Number"
              value={artistPhone}
              onChange={setArtistPhone}
              placeholder="+1 555 000 0000"
              type="tel"
              helper="Used by the team to send you SMS feedback and alerts"
            />
          </div>
        </section>

        {/* ── Do Not Disturb ────────────────────────────────── */}
        <section>
          <SectionHeading>Do Not Disturb</SectionHeading>
          <div className="card space-y-5">
            {/* DND toggle */}
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-zinc-200">DND Mode</p>
                <p className="text-xs text-zinc-500">Pause all agent messages immediately</p>
              </div>
              <Toggle enabled={dnd} onChange={setDnd} />
            </div>

            <div className="border-t border-surface-2" />

            {/* Quiet hours */}
            <div>
              <label className="block text-xs text-zinc-500 mb-2">Quiet hours</label>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[10px] text-zinc-600 mb-1">Start</label>
                  <input
                    type="time"
                    value={quietStart}
                    onChange={(e) => setQuietStart(e.target.value)}
                    className="w-full bg-surface-2 border border-surface-3 rounded-lg px-3 py-2 text-sm text-zinc-200 focus:outline-none focus:border-label-500 transition-colors"
                  />
                </div>
                <div>
                  <label className="block text-[10px] text-zinc-600 mb-1">End</label>
                  <input
                    type="time"
                    value={quietEnd}
                    onChange={(e) => setQuietEnd(e.target.value)}
                    className="w-full bg-surface-2 border border-surface-3 rounded-lg px-3 py-2 text-sm text-zinc-200 focus:outline-none focus:border-label-500 transition-colors"
                  />
                </div>
              </div>
            </div>

            {/* Day chips */}
            <div>
              <label className="block text-xs text-zinc-500 mb-2">DND days</label>
              <div className="flex gap-2 flex-wrap">
                {DAYS.map(({ key, label }) => (
                  <button
                    key={key}
                    onClick={() => toggleDay(key)}
                    className={`text-xs px-3 py-1.5 rounded-lg transition-colors font-medium ${
                      quietDays.includes(key)
                        ? "bg-label-500 text-black"
                        : "bg-surface-2 text-zinc-400 hover:text-zinc-200 hover:bg-surface-3"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </section>

        {/* ── Remote Server (Windows / multi-device mode) ──── */}
        {/* Hidden in browser mode — the web app IS the remote connection */}
        {isTauri() && (
        <section>
          <SectionHeading>Remote Server</SectionHeading>
          <div className="card space-y-4">
            <p className="text-[11px] text-zinc-500">
              To connect this app to another Hermes installation, enter its URL and API token. Leave blank when using Hermes on this computer.
            </p>
            <InputField
              label="Tunnel URL"
              value={remoteUrl}
              onChange={setRemoteUrl}
              placeholder="https://xxxx.trycloudflare.com"
              helper="Use the URL provided by the host Hermes installation"
            />
            <InputField
              label="API Token"
              value={apiToken}
              onChange={setApiToken}
              placeholder="Paste token from the host"
              type="password"
              helper="Run: cat ~/Library/'Application Support'/ai-record-label/api_token.txt on the Mac"
            />
            {remoteUrl && (
              <div className="flex items-center gap-2">
                <div className={`w-2 h-2 rounded-full ${remoteUrl.startsWith("https://") ? "bg-emerald-500" : "bg-red-500"}`} />
                <span className="text-[11px] text-zinc-500">
                  {remoteUrl.startsWith("https://") ? "Remote mode active — fetching from Mac" : "URL must start with https://"}
                </span>
              </div>
            )}
          </div>
        </section>
        )}

        {/* ── About / Diagnostics ───────────────────────────── */}
        <section>
          <SectionHeading>About &amp; Diagnostics</SectionHeading>
          <div className="card space-y-3">
            <DiagRow label="App Version" value="0.1.0" />
            <DiagRow label="Data Directory" value={dataDir ?? "loading…"} mono />
            <DiagRow label="Database" value={dbPath ?? "loading…"} mono />
          </div>
        </section>
      </div>

      {/* Sticky save bar */}
      <div className="fixed bottom-0 left-16 sm:left-32 right-0 bg-surface-0/90 backdrop-blur border-t border-surface-2 px-6 py-4 flex items-center justify-between">
        <span className={`text-sm transition-colors ${
          saveState === "saved" ? "text-emerald-400" :
          saveState === "error" ? "text-red-400" :
          "text-zinc-600"
        }`}>
          {saveState === "saved" && "✓ Saved"}
          {saveState === "error" && "Failed to save"}
        </span>
        <button
          onClick={handleSave}
          disabled={saveState === "saving"}
          className="btn-primary text-sm disabled:opacity-50"
        >
          {saveState === "saving" ? "Saving…" : "Save settings"}
        </button>
      </div>
    </div>
  );
}

function DiagRow({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-start justify-between gap-4">
      <span className="text-xs text-zinc-500 shrink-0">{label}</span>
      <span className={`text-xs text-zinc-400 text-right break-all ${mono ? "font-mono" : ""}`}>
        {value}
      </span>
    </div>
  );
}
