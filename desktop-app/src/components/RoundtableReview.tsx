import { useEffect, useMemo, useRef, useState } from "react";
import { isAgentName } from "../hooks/useAgentMessages";
import type { AgentName } from "../hooks/useAgentMessages";
import { useLiveMode } from "../hooks/useLiveMode";
import type { LiveModeMicState } from "../hooks/useLiveMode";
import { useSegments } from "../hooks/useSegments";
import { useVerdict } from "../hooks/useVerdict";
import { kickOffDebate, sendAgentMessage } from "../lib/hermes-bridge";
import type { Feedback, Track } from "../lib/hermes-bridge";
import { getActivePlaybackTime } from "../lib/track-playback";
import { subscribeVoicePlayback } from "../lib/voice-playback";
import { derivePipelinePhase } from "../lib/pipeline-phase";
import type { ReleaseState } from "../lib/state-machine";
import { AGENT_META, AGENT_ORDER, SUMMARY_INTENTS, HIDDEN_INTENTS } from "../lib/agents";
import { VERDICT_META } from "../lib/verdict";
import ArtworkVariants from "./ArtworkVariants";
import RoundTableCanvas from "./RoundTableCanvas";
import VoicePlayButton from "./VoicePlayButton";
import SegmentTimeline from "./SegmentTimeline";

const LIVE_MODE_STATUS_LABEL: Record<LiveModeMicState, string> = {
  off: "Playback caught up",
  "waiting-round": "Waiting for agents to finish…",
  "agents-speaking": "Agents speaking…",
  "requesting-mic": "Connecting microphone…",
  listening: "Listening…",
  recording: "Recording…",
  transcribing: "Transcribing…",
  submitting: "Sending…",
  "waiting-reply": "Waiting for a reply…",
  error: "Live Mode error",
};

const ART_STATES = new Set([
  "ART_NEEDED",
  "ART_SUBMITTED",
  "ART_APPROVED",
  "RELEASE_READY",
  "PREFLIGHT",
  "UPLOADING",
]);

interface Props {
  track: Track | null;
  messages: Feedback[];
  title?: string;
  onMessagesChanged?: () => void | Promise<void>;
  /** When set to the open track's id, Live Mode switches itself on once. */
  autoLiveTrackId?: number | null;
  markerFocus?: { ids: number[]; timestamp: number } | null;
  clearMarkerFocus?: () => void;
}

export default function RoundtableReview({
  track,
  messages,
  title = "Roundtable",
  onMessagesChanged,
  autoLiveTrackId = null,
  markerFocus = null,
  clearMarkerFocus,
}: Props) {
  const visibleMessages = useMemo(
    () =>
      messages
        .filter(
          (m) =>
            (m.direction === "inbound" || (m.direction === "outbound" && isAgentName(m.agent))) &&
            !HIDDEN_INTENTS.has(m.intent ?? ""),
        )
        .sort(
          (a, b) =>
            new Date(a.created_at).getTime() - new Date(b.created_at).getTime() || a.id - b.id,
        ),
    [messages],
  );

  const outboundStream = useMemo(
    () => visibleMessages.filter((m) => m.direction === "outbound" && isAgentName(m.agent)),
    [visibleMessages],
  );

  const [speakingId, setSpeakingId] = useState<number | null>(null);
  useEffect(() => subscribeVoicePlayback((snapshot) => setSpeakingId(snapshot.playing ? snapshot.messageId : null)), []);


  const outboundByAgent = useMemo(() => {
    const map = new Map<AgentName, Feedback[]>();
    for (const msg of outboundStream) {
      const list = map.get(msg.agent as AgentName) ?? [];
      list.push(msg);
      map.set(msg.agent as AgentName, list);
    }
    return map;
  }, [outboundStream]);

  const activeAgents = useMemo(
    () => AGENT_ORDER.filter((a) => (outboundByAgent.get(a) ?? []).length > 0),
    [outboundByAgent],
  );

  const summary = useMemo(
    () =>
      [...visibleMessages]
        .reverse()
        .find((m) => m.direction === "outbound" && SUMMARY_INTENTS.has(m.intent ?? "")) ?? null,
    [visibleMessages],
  );


  const phaseInfo = track ? derivePipelinePhase(track.state as ReleaseState, messages) : null;

  const { verdict, acting, act } = useVerdict(track?.id ?? null);
  const { segments } = useSegments(track?.id ?? null);
  const liveMode = useLiveMode({
    trackId: track?.id ?? null,
    outboundStream,
    phaseInfo,
    onMessageSent: onMessagesChanged,
  });

  // A freshly dropped track automatically plays the discussion as it arrives.
  // Microphone conversation is separately opt-in.
  const autoLiveDoneRef = useRef<number | null>(null);
  useEffect(() => {
    if (
      autoLiveTrackId != null &&
      track?.id === autoLiveTrackId &&
      autoLiveDoneRef.current !== autoLiveTrackId &&
      !liveMode.enabled
    ) {
      autoLiveDoneRef.current = autoLiveTrackId;
      liveMode.toggle();
    }
  }, [autoLiveTrackId, track?.id, liveMode]);

  const [selectedMessageId, setSelectedMessageId] = useState<number | null>(null);
  const [agentFilter, setAgentFilter] = useState<AgentName | null>(null);
  const [panel, setPanel] = useState<"discussion" | "verdict" | "artwork">("discussion");
  const [textPage, setTextPage] = useState(0);
  useEffect(() => { setSelectedMessageId(null); setAgentFilter(null); setPanel("discussion"); setTextPage(0); }, [track?.id]);
  useEffect(() => {
    if (!markerFocus) return;
    setPanel("discussion"); setAgentFilter(null); setSelectedMessageId(markerFocus.ids[0] ?? null); setTextPage(0);
  }, [markerFocus]);
  useEffect(() => {
    if (!speakingId) return;
    setPanel("discussion"); setAgentFilter(null); clearMarkerFocus?.(); setSelectedMessageId(speakingId); setTextPage(0);
  }, [speakingId]);
  const discussion = visibleMessages.filter((message) => (!markerFocus || markerFocus.ids.includes(message.id)) && (!agentFilter || message.agent === agentFilter));
  const selectedIndex = Math.max(0, discussion.findIndex((message) => message.id === selectedMessageId));
  const selected = discussion[selectedMessageId === null ? Math.max(0, discussion.length - 1) : selectedIndex] ?? null;
  const currentIndex = selected ? discussion.indexOf(selected) : 0;
  const chooseMessage = (id: number) => { setSelectedMessageId(id); setTextPage(0); };
  const clearFilter = () => { clearMarkerFocus?.(); setAgentFilter(null); setSelectedMessageId(null); setTextPage(0); };
  const selectAgent = (agent: AgentName | null) => { clearMarkerFocus?.(); setAgentFilter(agent); setPanel("discussion"); setSelectedMessageId(null); setTextPage(0); };
  const detailRef = useRef<HTMLDivElement>(null);
  const [detailSize, setDetailSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const element = detailRef.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      setDetailSize({ width: element.clientWidth, height: element.clientHeight });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [track?.id, panel, Boolean(selected)]);
  const splitText = (text: string) => {
    if (!detailSize.width || !detailSize.height) return [text];
    // Use the available detail pane, not a fixed number of words. Reserve space
    // for a possible wrap and conservatively account for the rendered font.
    const context = document.createElement("canvas").getContext("2d");
    if (!context) return [text];
    const style = detailRef.current && getComputedStyle(detailRef.current);
    context.font = style?.font || "14px sans-serif";
    const lineHeight = parseFloat(style?.lineHeight || "22") || 22;
    const lineLimit = Math.max(1, Math.floor(detailSize.height / lineHeight) - 1);
    const pages: string[] = [];
    let lines: string[] = [];
    let currentLine = "";
    const flushLine = () => {
      lines.push(currentLine);
      currentLine = "";
      if (lines.length === lineLimit) { pages.push(lines.join("\n")); lines = []; }
    };
    for (const paragraph of text.split("\n")) {
      for (const word of paragraph.split(/\s+/).filter(Boolean)) {
        const candidate = currentLine ? `${currentLine} ${word}` : word;
        if (currentLine && context.measureText(candidate).width > detailSize.width - 8) flushLine();
        currentLine = currentLine ? `${currentLine} ${word}` : word;
      }
      flushLine();
    }
    if (lines.length) pages.push(lines.join("\n"));
    return pages.length ? pages : [text];
  };
  const selectorPageSize = window.innerWidth >= 1500 && window.innerHeight >= 900 ? 20 : 12;
  const formatTimestamp = (seconds: number) => `${Math.floor(seconds / 60)}:${Math.floor(seconds % 60).toString().padStart(2, "0")}`;

  const [replyText, setReplyText] = useState("");
  const [replySending, setReplySending] = useState(false);
  const [replyError, setReplyError] = useState<string | null>(null);

  const handleSendReply = async () => {
    if (!track || !replyText.trim() || replySending) return;
    setReplySending(true);
    setReplyError(null);
    try {
      const message = replyText.trim();
      if (liveMode.enabled) {
        await liveMode.sendTextReply(message);
      } else {
        await sendAgentMessage("a_and_r", message, track.id, getActivePlaybackTime());
        await onMessagesChanged?.();
      }
      setReplyText("");
    } catch (err) {
      setReplyError(err instanceof Error ? err.message : "Failed to send message");
    } finally {
      setReplySending(false);
    }
  };

  if (!track) {
    return (
      <div className="card flex min-h-40 items-center justify-center">
        <p className="text-sm text-zinc-600">Select a track to open the roundtable.</p>
      </div>
    );
  }

  const showArtwork = ART_STATES.has(track.state);
  const reviewInProgress = track.state === "DRAFT" || track.state === "IN_REVIEW";
  const revisionAreas = verdict?.next_action_kind === "request_revision" && verdict.next_action_payload && "focus_areas" in verdict.next_action_payload
    ? verdict.next_action_payload.focus_areas
    : [];

  return (
    <div className="card flex min-h-0 flex-1 flex-col overflow-hidden p-2">
      <div className="flex shrink-0 items-center justify-between gap-3 pb-2">
        <div className="min-w-0 flex-1">
          <p className="text-[10px] font-semibold uppercase tracking-wide text-zinc-500">{title}</p>
          <h3 className="mt-0.5 truncate text-sm font-semibold text-zinc-100">
            {track.title ?? "Untitled Track"}
          </h3>
          {segments.length > 0 && (
            <div className="mt-1.5 max-w-xs">
              <SegmentTimeline segments={segments} durationSec={track.duration_seconds} />
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {activeAgents.length > 0 && (
            <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[10px] text-zinc-400">
              {activeAgents.length} active
            </span>
          )}
          {verdict ? (
            <span className="rounded-full bg-label-500/15 px-2 py-0.5 text-[10px] font-semibold text-label-300">
              Verdict: {VERDICT_META[verdict.recommendation].label}
            </span>
          ) : summary ? (
            <span className="rounded-full bg-blue-500/10 px-2 py-0.5 text-[10px] font-semibold text-blue-300">
              Conductor has a call
            </span>
          ) : null}
          <button
            type="button"
            onClick={() => {
              if (track.id != null) void kickOffDebate(track.id);
            }}
            disabled={reviewInProgress || !!track.is_demo}
            title="Agents argue it out with each other — listen in and interject anytime"
            className="rounded-full bg-violet-500/15 px-2 py-0.5 text-[10px] font-semibold text-violet-300 transition-colors hover:bg-violet-500/25"
          >
            {track.is_demo ? "Example review" : reviewInProgress ? "Reviewing automatically" : "Reopen discussion"}
          </button>
          <button
            type="button"
            onClick={liveMode.toggle}
            title="Listen to the chronological agent discussion"
            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold transition-colors ${
              liveMode.enabled
                ? "bg-emerald-500/20 text-emerald-300"
                : "bg-surface-2 text-zinc-400 hover:text-zinc-200"
            }`}
          >
            {liveMode.enabled ? "Stop listening" : "Listen to roundtable"}
          </button>
          {liveMode.enabled && !track.is_demo && (
            <button type="button" aria-pressed={liveMode.microphoneEnabled} onClick={liveMode.toggleMicrophone}
              className="rounded-full bg-surface-2 px-2 py-0.5 text-[10px] font-semibold text-zinc-300">
              {liveMode.microphoneEnabled ? "Mic on" : "Mic off"}
            </button>
          )}
        </div>
      </div>

      {liveMode.enabled && (
        <div className="mb-2 flex shrink-0 items-center gap-2 rounded-lg bg-surface-2 px-2.5 py-1.5 text-[10px]">
          <span className={liveMode.micState === "error" ? "text-red-400" : "text-zinc-400"}>
            {LIVE_MODE_STATUS_LABEL[liveMode.micState]}
          </span>
          {liveMode.error && (
            <>
              <span className="text-red-400">— {liveMode.error}</span>
              <button
                type="button"
                onClick={liveMode.retry}
                className="btn-ghost ml-auto px-2 py-0.5 text-[10px]"
              >
                Retry
              </button>
            </>
          )}
          {(liveMode.micState === "listening" || liveMode.micState === "recording") && (
            <>
              <div className="h-1.5 w-20 overflow-hidden rounded-full bg-surface-3" title="Microphone input level">
                <div
                  className={`h-full transition-[width] duration-100 ${
                    liveMode.micState === "recording" ? "bg-emerald-400" : "bg-label-400"
                  }`}
                  style={{ width: `${Math.max(3, liveMode.micLevel * 100)}%` }}
                />
              </div>
              <span className="text-zinc-500">
                {liveMode.micState === "recording" ? "Sends after 4.5s of silence" : "Speak naturally"}
              </span>
              {liveMode.micDiagnostics && (
                <div className="ml-auto flex min-w-0 items-center gap-1">
                  <select
                    aria-label="Microphone input"
                    value={liveMode.selectedMicId ?? liveMode.micDiagnostics.deviceId}
                    onChange={(event) => liveMode.selectMicrophone(event.target.value)}
                    className="max-w-48 rounded border border-surface-3 bg-surface-2 px-1 py-0.5 text-[9px] text-zinc-400"
                  >
                    {liveMode.micDiagnostics.availableInputs.map((input) => (
                      <option key={input.deviceId} value={input.deviceId}>{input.label}</option>
                    ))}
                  </select>
                  <label className="flex items-center gap-1 whitespace-nowrap text-[9px] text-zinc-500">
                    Gain {liveMode.micGain.toFixed(1)}×
                    <input
                      aria-label="Microphone gain"
                      type="range"
                      min="0.25"
                      max="4"
                      step="0.05"
                      value={liveMode.micGain}
                      onChange={(event) => liveMode.setMicGain(Number(event.target.value))}
                      className="h-1 w-20 accent-label-500"
                    />
                  </label>
                  <span
                    data-testid="mic-diagnostics"
                    className="whitespace-nowrap text-[9px] text-zinc-600"
                    title={`${liveMode.micDiagnostics.deviceLabel}; ${liveMode.micDiagnostics.frameCount} audio frames`}
                  >
                    {liveMode.micDiagnostics.trackMuted ? "muted" : `${Math.max(-96, Math.round(20 * Math.log10(Math.max(liveMode.micDiagnostics.rawRms, 0.000016))))} dB`} · neural {Math.round(liveMode.micDiagnostics.neuralSpeech * 100)}%
                  </span>
                </div>
              )}
            </>
          )}
        </div>
      )}

      <div className="mb-2 flex shrink-0 items-center gap-2">
        <input
          type="text"
          value={replyText}
          onChange={(e) => setReplyText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void handleSendReply(); }}
          disabled={!!track.is_demo}
          placeholder={track.is_demo ? "Drop your own track to join the discussion" : "Reply to the table…"}
          className="flex-1 rounded-lg border border-surface-3 bg-surface-2 px-2.5 py-1.5 text-xs text-zinc-200 placeholder-zinc-600 focus:border-zinc-500 focus:outline-none"
        />
        <button
          type="button"
          onClick={() => { void handleSendReply(); }}
          disabled={!!track.is_demo || replySending || !replyText.trim()}
          className="btn-primary px-3 py-1.5 text-xs disabled:opacity-40"
        >
          Send
        </button>
      </div>
      {replyError && <p className="mb-2 shrink-0 text-[10px] text-red-400">{replyError}</p>}
      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-3 overflow-hidden">
        <div className="flex min-h-0 min-w-0 items-center justify-center">
          <div className="aspect-square h-full max-h-full max-w-full">
            <RoundTableCanvas
              track={track}
              outboundByAgent={outboundByAgent}
              outboundStream={outboundStream}
              phaseInfo={phaseInfo}
              verdict={verdict}
              onAct={() => { void act(); }}
              acting={acting || !!track.is_demo}
              onSelectAgent={selectAgent}
            />
          </div>
        </div>
        <section className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-xl border border-surface-3 bg-surface-2 p-3" aria-label="Roundtable discussion">
          <div className="flex shrink-0 items-center gap-2 border-b border-surface-3 pb-2">
            <button type="button" onClick={() => { setPanel("discussion"); setTextPage(0); }} className={`rounded-md px-2 py-1 text-xs font-semibold ${panel === "discussion" ? "bg-label-500/20 text-label-300" : "text-zinc-400"}`}>Discussion</button>
            {verdict && <button type="button" onClick={() => { setPanel("verdict"); setTextPage(0); }} className={`rounded-md px-2 py-1 text-xs font-semibold ${panel === "verdict" ? "bg-label-500/20 text-label-300" : "text-zinc-400"}`}>Conclusion</button>}
            {showArtwork && <button type="button" onClick={() => { setPanel("artwork"); setTextPage(0); }} className={`rounded-md px-2 py-1 text-xs font-semibold ${panel === "artwork" ? "bg-label-500/20 text-label-300" : "text-zinc-400"}`}>Artwork</button>}
          </div>
          {panel === "artwork" && showArtwork ? <ArtworkVariants trackId={track.id} trackTitle={track.title ?? "Untitled"} /> : panel === "verdict" && verdict ? (() => {
            const content = splitText([verdict.reasoning, ...revisionAreas.map((area, index) => `Revision ${index + 1}: ${area}`)].join("\n\n"));
            const page = Math.min(textPage, content.length - 1);
            return <div className="min-h-0 flex flex-1 flex-col gap-3 pt-3"><p className="text-xs font-semibold uppercase tracking-wider text-label-400">{VERDICT_META[verdict.recommendation].label}</p><h4 className="text-lg font-semibold leading-snug text-zinc-100">{verdict.headline}</h4><div ref={detailRef} className="min-h-0 flex-1 break-words whitespace-pre-wrap text-sm leading-relaxed text-zinc-300">{content[page]}</div><div className="flex min-h-7 items-center justify-between text-xs">{content.length > 1 && <><button type="button" disabled={page === 0} onClick={() => setTextPage(page - 1)} className="btn-ghost disabled:opacity-30">Previous detail</button><span className="text-zinc-400">{page + 1} / {content.length}</span><button type="button" disabled={page === content.length - 1} onClick={() => setTextPage(page + 1)} className="btn-ghost disabled:opacity-30">Next detail</button></>}</div></div>;
          })() : <>
            <div className="flex shrink-0 items-center justify-between py-2 text-xs text-zinc-400"><span>{markerFocus ? `Timestamp ${formatTimestamp(markerFocus.timestamp)}` : agentFilter ? AGENT_META[agentFilter].label : "Chronological messages"}</span>{(markerFocus || agentFilter) && <button type="button" className="text-label-300" onClick={clearFilter}>Show all</button>}</div>
            {selected ? (() => {
              const meta = isAgentName(selected.agent) ? AGENT_META[selected.agent] : null;
              const content = splitText(selected.message);
              const page = Math.min(textPage, content.length - 1);
              const listStart = Math.max(0, Math.floor(currentIndex / selectorPageSize) * selectorPageSize);
              return <>
                <div className="grid shrink-0 grid-cols-4 gap-1 pb-2 2xl:grid-cols-5">
                  {discussion.slice(listStart, listStart + selectorPageSize).map((message, index) => <button type="button" key={message.id} onClick={() => chooseMessage(message.id)} className={`truncate rounded-md px-2 py-1 text-left text-[11px] ${message.id === selected.id ? "border border-label-500/50 bg-label-500/10 text-zinc-100" : "border border-surface-3 text-zinc-400"}`}>{listStart + index + 1}. {message.direction === "inbound" ? "You" : isAgentName(message.agent) ? AGENT_META[message.agent].label : message.agent}</button>)}
                </div>
                <article className="flex min-h-0 flex-1 flex-col gap-3 rounded-lg border border-surface-3 bg-surface-1 p-3" aria-live="polite">
                  <div className="flex items-center gap-2"><span className="font-semibold" style={{ color: meta?.svgColor }}>{selected.direction === "inbound" ? "You" : meta?.label ?? selected.agent}</span>{selected.id === speakingId && <span className="text-[10px] text-label-300">Speaking</span>}{selected.timestamp_sec != null && <span className="text-xs text-zinc-500">{formatTimestamp(selected.timestamp_sec)}</span>}{selected.direction === "outbound" && <div className="ml-auto"><VoicePlayButton messageId={selected.id} /></div>}</div>
                  <div ref={detailRef} className="min-h-0 flex-1 break-words whitespace-pre-wrap text-sm leading-relaxed text-zinc-300">{content[page]}</div>
                  <div className="flex min-h-7 items-center justify-between text-xs">{content.length > 1 && <><button type="button" disabled={page === 0} onClick={() => setTextPage(page - 1)} className="btn-ghost disabled:opacity-30">Previous detail</button><span className="text-zinc-400">{page + 1} / {content.length}</span><button type="button" disabled={page === content.length - 1} onClick={() => setTextPage(page + 1)} className="btn-ghost disabled:opacity-30">Next detail</button></>}</div>
                </article>
                <div className="flex shrink-0 items-center justify-between pt-2 text-xs"><button type="button" disabled={currentIndex === 0} onClick={() => chooseMessage(discussion[currentIndex - 1].id)} className="btn-ghost disabled:opacity-30">Previous message</button><span className="text-zinc-400">{currentIndex + 1} / {discussion.length}</span><button type="button" disabled={currentIndex === discussion.length - 1} onClick={() => chooseMessage(discussion[currentIndex + 1].id)} className="btn-ghost disabled:opacity-30">Next message</button></div>
              </>;
            })() : <p className="text-xs text-zinc-500">The discussion will appear here as each member speaks.</p>}
          </>}
        </section>
      </div>
    </div>
  );
}
