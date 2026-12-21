import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useProjects, useTracks } from "../hooks/useHermesDB";
import { useAgentMessages } from "../hooks/useAgentMessages";
import { deleteTrackTracking, getProviderKeyStatus, getVoiceStatus, transitionTrackState, vaultTrack } from "../lib/hermes-bridge";
import RoundtableReview from "../components/RoundtableReview";
import CalendarPopup from "../components/CalendarPopup";
import TrackPlayerBar from "../components/TrackPlayerBar";
import { preloadTrackAudio } from "../lib/track-playback";
import { AUDIO_EXTENSIONS, collectAudioFromDrop, isAudioFile, uploadFiles } from "../lib/intake";
import { RELEASE_STATES, STATE_COLORS, STATE_LABELS } from "../lib/state-machine";
import type { ReleaseState } from "../lib/state-machine";

export default function Hub() {
  const location = useLocation();
  const navigate = useNavigate();
  const { tracks, refresh: refreshTracks } = useTracks();
  const { projects } = useProjects();
  const [selectedTrackId, setSelectedTrackId] = useState<number | null>(null);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [markerFocus, setMarkerFocus] = useState<{ ids: number[]; timestamp: number } | null>(null);
  useEffect(() => { setMarkerFocus(null); }, [selectedTrackId]);
  // Set only by the drop flows — a freshly dropped track opens straight into Live Mode.
  const [autoLiveTrackId, setAutoLiveTrackId] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const dragCounter = useRef(0);
  const [intakeState, setIntakeState] = useState<"idle" | "uploading" | "done" | "error">("idle");
  const [intakeProgress, setIntakeProgress] = useState(0);
  const [intakeName, setIntakeName] = useState("");
  const fileInput = useRef<HTMLInputElement>(null);
  const [intakeError, setIntakeError] = useState("");
  const [voiceReady, setVoiceReady] = useState(false);
  useEffect(() => {
    void getVoiceStatus().then(status => setVoiceReady(status.provider === "fish-local" ? status.local_ready : status.provider === "fish-cloud" ? status.cloud_key_set : status.elevenlabs_key_set)).catch(() => setVoiceReady(false));
  }, []);

  useEffect(() => {
    const prevent = (e: DragEvent) => e.preventDefault();
    document.addEventListener("dragover", prevent);
    document.addEventListener("drop", prevent);
    return () => {
      document.removeEventListener("dragover", prevent);
      document.removeEventListener("drop", prevent);
    };
  }, []);

  // When navigated here from /drop with selectNewest flag
  useEffect(() => {
    if ((location.state as { selectNewest?: boolean })?.selectNewest && tracks.length > 0) {
      const newest = [...tracks].sort((a, b) => b.id - a.id)[0];
      if (newest) {
        setSelectedTrackId(newest.id);
        setAutoLiveTrackId(voiceReady && !newest.is_demo ? newest.id : null);
        navigate(location.pathname + location.search, { replace: true, state: null });
      }
    }
  }, [location.state, location.pathname, location.search, navigate, tracks, voiceReady]);

  // When dropped directly on the Hub page
  useEffect(() => {
    if (intakeState !== "done" || tracks.length === 0) return;
    const newest = [...tracks].sort((a, b) => b.id - a.id)[0];
    if (newest) {
      setSelectedTrackId(newest.id);
      setAutoLiveTrackId(voiceReady && !newest.is_demo ? newest.id : null);
    }
    setIntakeState("idle");
  }, [intakeState, tracks, voiceReady]);

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    dragCounter.current = 0;
    setDragOver(false);
    const { files, name } = await collectAudioFromDrop(e.dataTransfer);
    await submitAudio(files, name);
  };

  const submitAudio = async (files: File[], name: string) => {
    if (files.length === 0) return;
    const keys = await getProviderKeyStatus().catch(() => null);
    if (keys && !keys.OPENROUTER_API_KEY) {
      setIntakeError("Connect your OpenRouter key in Settings, then restart Hermes before submitting a song.");
      setIntakeState("error");
      return;
    }
    setIntakeName(name);
    setIntakeState("uploading");
    setIntakeProgress(0);
    setIntakeError("");
    try {
      await uploadFiles(files, name, (pct) => setIntakeProgress(pct));
      await refreshTracks();
      setIntakeState("done");
    } catch (error) {
      setIntakeError(error instanceof Error ? error.message : String(error));
      setIntakeState("error");
    }
  };

  // Kanban: every non-vaulted track, grouped by pipeline state in pipeline order.
  const projectTitle = (id: number | null) =>
    id == null ? null : projects.find((p) => p.id === id)?.title ?? null;
  const boardTracks = tracks.filter((t) => t.state !== "VAULT");
  const boardColumns = RELEASE_STATES.map((state) => ({
    state,
    items: boardTracks.filter((t) => t.state === state).sort((a, b) => b.id - a.id),
  })).filter((col) => col.items.length > 0);

  // No auto-start: the roundtable only opens once a track is dropped or a card is clicked.
  const selectedTrack =
    selectedTrackId == null
      ? null
      : boardTracks.find((t) => t.id === selectedTrackId) ?? null;
  const { messages, loading: messagesLoading, refresh: refreshMessages } = useAgentMessages(
    selectedTrack?.id ?? null,
  );

  useEffect(() => {
    if (selectedTrack?.id) {
      void preloadTrackAudio(selectedTrack.id);
    }
  }, [selectedTrack?.id]);

  const handleVault = async (trackId: number) => {
    await vaultTrack(trackId);
    if (selectedTrackId === trackId) setSelectedTrackId(null);
    await refreshTracks();
  };

  const handleDelete = async (trackId: number) => {
    await deleteTrackTracking(trackId);
    if (selectedTrackId === trackId) setSelectedTrackId(null);
    await refreshTracks();
  };

  const handleApprove = async (trackId: number) => {
    await transitionTrackState(trackId, "APPROVED");
    await refreshTracks();
  };

  return (
    <div
      className="flex h-full min-h-0 w-full flex-col overflow-hidden bg-surface-0 relative"
      onDragEnter={(e) => { e.preventDefault(); dragCounter.current++; setDragOver(true); }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={() => { dragCounter.current--; if (dragCounter.current === 0) setDragOver(false); }}
      onDrop={(e) => void handleDrop(e)}
    >
      {calendarOpen && <CalendarPopup onClose={() => setCalendarOpen(false)} />}
      <div className="flex h-full min-h-0 w-full flex-col overflow-hidden px-3 py-2 lg:px-4">
        <div className="mb-3 flex shrink-0 items-center justify-between gap-4 border-b border-surface-3 pb-3">
          <div className="min-w-0">
            <div className="text-[11px] font-semibold uppercase tracking-[0.22em] text-zinc-500">
              Label floor
            </div>
            <h1 className="mt-1 text-lg font-semibold text-zinc-100">Roundtable</h1>
          </div>
          <div className="flex items-center gap-2">
            {selectedTrack && (
              <span className={`state-badge text-white ${STATE_COLORS[selectedTrack.state as ReleaseState] ?? "bg-zinc-600"}`}>
                {STATE_LABELS[selectedTrack.state as ReleaseState] ?? selectedTrack.state}
              </span>
            )}
            {selectedTrack && !selectedTrack.is_demo && selectedTrack.state === "FEEDBACK_GIVEN" && (
              <button
                type="button"
                onClick={() => void handleApprove(selectedTrack.id)}
                className="btn-ghost border-emerald-500/40 text-xs px-2.5 py-2 text-emerald-300 hover:text-emerald-200"
              >
                Approve
              </button>
            )}
            {selectedTrack && (
              <button
                type="button"
                title="Vault this track"
                onClick={() => void handleVault(selectedTrack.id)}
                className="btn-ghost text-xs px-2.5 py-2"
              >
                Vault
              </button>
            )}
            {selectedTrack && (
              <button
                type="button"
                title="Delete this track"
                onClick={() => void handleDelete(selectedTrack.id)}
                className="btn-ghost text-xs px-2.5 py-2 text-red-300 hover:text-red-200"
              >
                Delete
              </button>
            )}
            <button type="button" onClick={() => setCalendarOpen(true)} aria-haspopup="dialog" className="btn-ghost text-xs px-2.5 py-2">Calendar</button>
            <input ref={fileInput} type="file" multiple accept={AUDIO_EXTENSIONS.join(",")} aria-label="Choose audio tracks" className="sr-only" onChange={event => {
              const files = Array.from(event.target.files ?? []).filter(file => isAudioFile(file.name));
              event.target.value = "";
              void submitAudio(files, files.length === 1 ? files[0].name.replace(/\.[^/.]+$/, "") : "Selected tracks");
            }} />
            <button type="button" disabled={intakeState === "uploading"} onClick={() => fileInput.current?.click()} className="btn-primary text-sm">Drop track</button>
          </div>
        </div>

        <div className="mb-3 flex shrink-0 gap-3 overflow-x-auto pb-1">
          {boardColumns.length === 0 && (
            <div className="flex h-16 w-full items-center justify-center rounded-lg border border-dashed border-surface-3">
              <p className="text-xs text-zinc-600">
                No tracks yet — drop audio anywhere to start the roundtable.
              </p>
            </div>
          )}
          {boardColumns.map((col) => (
            <div key={col.state} className="flex shrink-0 flex-col gap-1">
              <div className="flex items-center gap-1.5 px-0.5">
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${STATE_COLORS[col.state]}`} />
                <span className="truncate text-[10px] font-semibold uppercase tracking-wide text-zinc-400">
                  {STATE_LABELS[col.state]}
                </span>
                <span className="text-[10px] text-zinc-600">{col.items.length}</span>
              </div>
              <div className="flex gap-1.5">
                {col.items.map((track) => {
                  const isCurrent = track.id === selectedTrack?.id;
                  const project = projectTitle(track.project_id);
                  return (
                    <button
                      key={track.id}
                      type="button"
                      onClick={() => setSelectedTrackId(track.id)}
                      title={project ? `Project: ${project}` : undefined}
                      className={`w-36 rounded-lg border px-2 py-1 text-left transition-colors ${
                        isCurrent
                          ? "border-label-500/50 bg-label-500/10"
                          : "border-surface-3 bg-surface-1/60 hover:bg-surface-2"
                      }`}
                    >
                      <p className="truncate text-xs font-medium text-zinc-200">
                        {track.title ?? "Untitled"}{!!track.is_demo && <span className="ml-1.5 text-[10px] text-amber-400">Demo</span>}
                      </p>
                      <p className="mt-0.5 truncate text-[10px] text-zinc-500">
                        {[project, track.format].filter(Boolean).join(" · ") || "—"}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>

        <TrackPlayerBar track={selectedTrack} messages={messages} onMarkerFocus={setMarkerFocus} />

        <section className="mt-1 flex min-h-0 flex-1 flex-col">
          <RoundtableReview
            track={selectedTrack}
            messages={messages}
            title={messagesLoading ? "Roundtable · syncing" : "Live roundtable"}
            onMessagesChanged={refreshMessages}
            autoLiveTrackId={autoLiveTrackId}
            markerFocus={markerFocus}
            clearMarkerFocus={() => setMarkerFocus(null)}
          />
        </section>
      </div>

      {dragOver && (
        <div className="absolute inset-0 z-50 flex items-center justify-center bg-surface-0/90 pointer-events-none">
          <div className="text-center">
            <div className="text-5xl mb-4 select-none">🎵</div>
            <p className="text-xl font-semibold text-zinc-200">Drop to begin intake</p>
          </div>
        </div>
      )}
      {intakeState === "uploading" && (
        <div className="absolute inset-0 z-40 flex items-center justify-center bg-surface-0/80 backdrop-blur-sm pointer-events-none">
          <div className="text-center">
            <p className="text-sm text-zinc-400 mb-3 truncate max-w-xs">{intakeName}</p>
            <div className="w-64 bg-surface-2 rounded-full h-2 overflow-hidden">
              <div
                className="h-2 bg-label-500 rounded-full transition-all duration-300"
                style={{ width: `${intakeProgress}%` }}
              />
            </div>
            <p className="text-xs text-zinc-500 mt-2">{intakeProgress}%</p>
          </div>
        </div>
      )}
      {intakeState === "error" && (
        <div className="absolute bottom-6 left-1/2 -translate-x-1/2 z-40 rounded-lg border border-red-500/30 bg-red-900/20 px-4 py-2">
          <p className="text-xs text-red-300">
            Intake failed{intakeError ? ` — ${intakeError}` : "."}
          </p>
        </div>
      )}
    </div>
  );
}
