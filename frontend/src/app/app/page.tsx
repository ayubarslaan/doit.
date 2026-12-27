"use client";

import { useRouter } from "next/navigation";
import Companion from "@/components/companion/Companion";
import ReactiveAudio from "@/components/companion/ReactiveAudio";
import { emitCompanionEvent } from "@/lib/companion/events";
import { expressionEvent } from "@/lib/companion/state-machine";
import { monitorMicrophone, type AudioLevelMonitor } from "@/lib/companion/audio-reactivity";
import {
  attemptOpeningPlaybackOnce,
  cancelOpeningPlayback,
  CLOSING_MESSAGE,
  ENGLISH_OPENING_GREETING,
  nextOpeningSpeechKey,
  openingAudioFor,
  openingSpeechKey,
  openingSpeechOnce,
  openingSpeechState,
  prepareGreetingAudio,
  resumeOpeningPlayback,
  shouldShowOpeningGreeting,
  type GreetingSpeechState,
} from "@/lib/companion/opening-greeting";
import {
  createAutonomousVoiceController,
  type AutonomousVoiceController,
  type StreamTurnCallbacks,
} from "@/lib/voice/autonomous-voice-controller";
import {
  createBrowserPlayback,
  openBrowserMicrophone,
} from "@/lib/voice/browser-voice-adapters";
import {
  initialVoiceSessionContext,
  voiceStateLabel,
  voiceStateToCompanionEvent,
  type VoiceSessionContext,
} from "@/lib/voice/voice-state-machine";
import {
  createRequestGate,
  createTimedAbortController,
  DEFAULT_FALLBACK_TIMEOUT_MS,
  DEFAULT_STREAM_TIMEOUT_MS,
  DEFAULT_STT_TIMEOUT_MS,
  isRequestGenerationCurrent,
  isSseTurnComplete,
  shouldFallbackToNonStreaming,
} from "@/lib/voice/request-helpers";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, FormEvent } from "react";
import { fetchWithSession } from "@/lib/session-fetch";

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  audioBase64?: string | null;
  audioSegments?: string[];
  streamComplete?: boolean;
  speechError?: string | null;
  orbExpression?: string | null;
  taskPlan?: TaskPlan | null;
  contextualSuggestion?: ContextualSuggestion | null;
  contextualActionProposal?: ContextualActionProposal | null;
  metadata?: { quest_proposal?: TaskPlan | null; orb_expression?: string | null; contextual_suggestion?: ContextualSuggestion | null; contextual_action_proposal?: ContextualActionProposal | null; capability?: CapabilityData | null };
}
interface CapabilityData {
  type: "email_summary" | "email_draft" | "social_drafts" | "video" | "video_breakdown" | string;
  status?: string;
  folder?: "drafts" | "inbox" | string;
  draft?: string;
  sent?: boolean;
  published?: boolean;
  url?: string;
  title?: string;
  author?: string;
  transcript?: string;
  messages?: Array<{ id: string; sender?: string; subject?: string; snippet?: string; date?: string; category?: string }>;
  drafts?: Array<{ id: string; platform: string; topic: string; content: string; evaluation?: unknown }>;
}
interface ContextualActionProposal {
  id: string;
  domain: string;
  capability_id: string;
  status: "proposed" | "needs_clarification" | "unsupported" | "discussion" | "authorized" | "rejected";
  proposal: { summary?: string; required_clarification?: string[]; unsupported_reason?: string; authorization_boundary?: string; };
  capability?: { implemented?: boolean };
}
interface ContextualSuggestion {
  id: string;
  status: "proposed" | "approved" | "dismissed";
  about?: string | null;
  significance?: string | null;
  relevance?: string | null;
  related_context?: string | null;
  proposed_action?: string | null;
  suggestion?: string | null;
  approval_effect?: string | null;
  companion_message?: string;
}
interface EmailMessage { id: string; sender: string; subject: string; snippet: string; date: string; }

function CapabilityDraftCard({
  message, apiUrl, conversationId, onSaved,
}: {
  message: ChatMessage;
  apiUrl: string;
  conversationId: string | null;
  onSaved: (next: ChatMessage) => void;
}) {
  const capability = message.metadata?.capability;
  const [draft, setDraft] = useState(capability?.draft ?? "");
  const [socialDrafts, setSocialDrafts] = useState(capability?.drafts ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async (content: string, draftId?: string) => {
    if (!conversationId) return;
    setBusy(true); setError("");
    try {
      const response = await fetchWithSession(`${apiUrl}/api/assistant/draft`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: conversationId, request_id: crypto.randomUUID(), message_id: message.id, content, ...(draftId ? { draft_id: draftId } : {}) }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not save this draft.");
      const updatedCapability = data.assistant_message?.metadata?.capability as CapabilityData | undefined;
      if (updatedCapability) onSaved({ ...message, id: data.assistant_message.id, content: data.assistant_message.content, metadata: { ...message.metadata, capability: updatedCapability } });
    } catch (err) { setError(err instanceof Error ? err.message : "Could not save this draft."); }
    finally { setBusy(false); }
  };

  if (capability?.type === "email_draft") return <section className="mt-3 rounded-xl border border-sky-400/15 bg-sky-400/[0.04] p-3" aria-label="Editable email draft">
    <p className="text-xs font-medium text-sky-300">Email draft · not sent</p>
    <textarea aria-label="Email draft text" value={draft} onChange={(event) => setDraft(event.target.value)} rows={6} className="mt-2 w-full rounded-lg border border-white/10 bg-black/20 p-3 text-sm text-zinc-200" />
    <button type="button" disabled={busy || !draft.trim()} onClick={() => void save(draft)} className="mt-2 rounded-lg border border-sky-400/20 px-3 py-2 text-xs text-sky-200 disabled:opacity-40">{busy ? "Saving…" : "Save draft edits"}</button>
    {error && <p role="alert" className="mt-2 text-xs text-rose-300">{error}</p>}
  </section>;
  if (capability?.type === "email_summary") return <section className="mt-3 space-y-2" aria-label={capability.folder === "drafts" ? "Retrieved email drafts" : "Email results"}>
    {(capability.messages ?? []).map((item) => <article key={item.id} className="rounded-xl border border-white/[0.08] bg-black/10 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2"><p className="min-w-0 text-sm text-zinc-200">{item.subject || "(No subject)"}</p>{item.category && <span className="rounded-full border border-sky-300/15 px-2 py-1 text-[10px] text-sky-200">{item.category}</span>}</div>
      {item.sender && <p className="mt-1 truncate text-xs text-zinc-500">{item.sender}</p>}
      {item.snippet && <p className="mt-2 text-xs leading-relaxed text-zinc-400">{item.snippet}</p>}
    </article>)}
  </section>;
  if (capability?.type === "social_drafts") return <section className="mt-3 space-y-3" aria-label="Editable social drafts">
    {socialDrafts.map((item) => <div key={item.id} className="rounded-xl border border-violet-400/15 bg-violet-400/[0.04] p-3"><p className="text-xs font-medium capitalize text-violet-300">{item.platform} draft · not published</p><textarea aria-label={`${item.platform} draft text`} value={item.content} onChange={(event) => setSocialDrafts((current) => current.map((draftItem) => draftItem.id === item.id ? { ...draftItem, content: event.target.value } : draftItem))} rows={5} className="mt-2 w-full rounded-lg border border-white/10 bg-black/20 p-3 text-sm text-zinc-200" /><button type="button" disabled={busy || !item.content.trim()} onClick={() => void save(item.content, item.id)} className="mt-2 rounded-lg border border-violet-400/20 px-3 py-2 text-xs text-violet-200 disabled:opacity-40">Save edits</button></div>)}
    {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
  </section>;
  return null;
}

function VideoTranscriptCard({
  capability, apiUrl, conversationId, onComplete,
}: {
  capability: CapabilityData;
  apiUrl: string;
  conversationId: string | null;
  onComplete: (assistant: ChatMessage) => void;
}) {
  const [, setTranscript] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (capability.status !== "transcript_unavailable") return null;
  const analyze = async () => {
    if (!conversationId || !capability.url || !transcript.trim()) return;
    setBusy(true); setError("");
    try {
      const response = await fetchWithSession(`${apiUrl}/api/assistant/message`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ conversation_id: conversationId, request_id: crypto.randomUUID(), content: `Break down this YouTube video: ${capability.url}`, transcript }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not analyze this transcript.");
      onComplete({ ...data.assistant_message, role: "assistant", audioBase64: data.speech?.audio_base64, speechError: data.speech?.error });
    } catch (err) { setError(err instanceof Error ? err.message : "Could not analyze this transcript."); }
    finally { setBusy(false); }
  };
  return <section className="mt-3 rounded-xl border border-amber-400/15 bg-amber-400/[0.04] p-3" aria-label="Video transcript input">
    <p className="text-xs text-amber-200">Transcript unavailable from an authorized source. Paste transcript text to analyze this video.</p>
    <textarea aria-label="Video transcript" value={transcript} onChange={(event) => setTranscript(event.target.value)} rows={5} className="mt-2 w-full rounded-lg border border-white/10 bg-black/20 p-3 text-sm text-zinc-200" />
    <button type="button" disabled={busy || !transcript.trim()} onClick={() => void analyze()} className="mt-2 rounded-lg border border-amber-400/20 px-3 py-2 text-xs text-amber-100 disabled:opacity-40">{busy ? "Analyzing…" : "Analyze transcript"}</button>
    {error && <p role="alert" className="mt-2 text-xs text-rose-300">{error}</p>}
  </section>;
}

function EmailInbox({ apiUrl, onAnalyze, demoMode = false }: { apiUrl: string; onAnalyze: (email: string, messageId: string) => Promise<void>; demoMode?: boolean }) {
  const [email, setEmail] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [messages, setMessages] = useState<EmailMessage[]>([]);
  const [events, setEvents] = useState<Array<{ summary: string; start: string | null; end: string | null }>>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    if (demoMode) {
      // Demo mode clears the connected account view when this effect runs.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setEmail("");
      setMessages([]);
      setEvents([]);
      setLoaded(true);
      setError("");
      return () => { active = false; };
    }
    void fetchWithSession(`${apiUrl}/auth/google/status`).then((response) => response.json()).then(async (data) => {
      if (!active) return;
      const connected = data.connected === true ? data.accounts?.[0]?.email : undefined;
      if (!connected) {
        setEmail("");
        setMessages([]);
        setEvents([]);
        return;
      }
      setEmail(connected);
      setLoaded(false);
    }).catch(() => { if (active) { setEmail(""); setMessages([]); setEvents([]); setError("Could not verify Google connection."); } });
    return () => { active = false; };
  }, [apiUrl, demoMode]);
  const loadWorkspace = async () => {
    if (!email || demoMode) return;
    setBusy(true);
    setError("");
    try {
      const [inbox, day] = await Promise.all([
        fetchWithSession(`${apiUrl}/api/gmail/messages?max_results=5`, { cache: "no-store" }),
        fetchWithSession(`${apiUrl}/auth/google/day`, { cache: "no-store" }),
      ]);
      if (!inbox.ok || !day.ok) throw new Error("Could not load Google Workspace data.");
      const [inboxData, dayData] = await Promise.all([inbox.json(), day.json()]);
      setMessages(inboxData.messages || []);
      setEvents(dayData.events || []);
      setLoaded(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load Google Workspace data.");
    } finally {
      setBusy(false);
    }
  };
  return <section className="karya-email-context" aria-label={demoMode ? "My Day, Demo Workspace" : "My Day, Google Workspace"}>
    <div className="flex items-center justify-between gap-3"><div><p className="karya-eyebrow">{demoMode ? "DEMO WORKSPACE" : "YOUR GOOGLE WORKSPACE"}</p><h2 className="mt-1 text-sm font-medium text-zinc-100">My Day</h2><p className="mt-1 text-xs text-zinc-500">{email || (demoMode ? "Demo Workspace" : "Connect Google to personalize your day.")}</p></div>
      {!email && !demoMode && <a href={`${apiUrl}/auth/google/login`} className="rounded-lg border border-amber-400/20 px-3 py-2 text-xs text-amber-200">Connect Google</a>}
      {email && <button type="button" disabled={busy} onClick={() => void loadWorkspace()} className="rounded-lg border border-amber-400/20 px-3 py-2 text-xs text-amber-200 disabled:opacity-50">{busy ? "Loading…" : loaded ? "Refresh My Day" : "Load My Day"}</button>}
    </div>
    {demoMode && <div className="mt-4 space-y-3"><p className="rounded-lg border border-white/[.06] bg-white/[.025] px-3 py-2 text-[10px] text-zinc-400">Synthetic preview · no Google account connected</p><div><h3 className="text-[10px] uppercase tracking-[.16em] text-zinc-500">Today & upcoming</h3><div className="mt-2 rounded-lg bg-white/[.035] px-3 py-2"><p className="text-xs text-zinc-200">Project check-in</p><p className="mt-1 text-[10px] text-zinc-500">Today · 2:00 PM</p></div></div><div><h3 className="text-[10px] uppercase tracking-[.16em] text-zinc-500">Sample email</h3><div className="mt-2 rounded-xl border border-white/[.06] p-3"><p className="text-sm text-zinc-200">Workshop notes and next steps</p><p className="mt-1 text-xs text-zinc-500">A sample message with a Friday follow-up.</p></div></div></div>}
    {email && loaded && <><div className="mt-4"><h3 className="text-[10px] uppercase tracking-[.16em] text-zinc-500">Today & upcoming</h3>{events.length ? <div className="mt-2 space-y-1">{events.slice(0,4).map((event,index) => <div key={`${event.summary}-${index}`} className="rounded-lg bg-white/[.035] px-3 py-2"><p className="truncate text-xs text-zinc-200">{event.summary}</p><p className="mt-1 text-[10px] text-zinc-500">{event.start ? new Date(event.start).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }) : "All day"}</p></div>)}</div> : <p className="mt-2 text-xs text-zinc-500">No upcoming events found, or Calendar access is not connected.</p>}</div><div className="mt-4"><h3 className="text-[10px] uppercase tracking-[.16em] text-zinc-500">Important email</h3><div className="mt-2 space-y-2">{messages.slice(0,3).map((item) => <div key={item.id} className="flex items-center justify-between gap-3 rounded-xl border border-white/[.06] p-3"><div className="min-w-0"><p className="truncate text-sm text-zinc-200">{item.subject}</p><p className="mt-1 truncate text-xs text-zinc-500">{item.sender} · {item.snippet}</p></div><button type="button" disabled={busy} onClick={() => { setBusy(true); void onAnalyze(email, item.id).catch((err) => setError(err instanceof Error ? err.message : "Could not analyze email.")).finally(() => setBusy(false)); }} className="shrink-0 rounded-lg bg-amber-500/10 px-3 py-2 text-xs text-amber-200 disabled:opacity-40">{busy ? "Thinking…" : "Discuss"}</button></div>)}</div></div></>}
    {error && <p className="mt-2 text-xs text-amber-300">{error}</p>}
  </section>;
}

interface VerifiedMilestone {
  id: string;
  landmark_name: string;
  completed_at: string;
  objective: string;
  world_name: string;
}

function VerifiedMilestones({ apiUrl }: { apiUrl: string }) {
  const [milestones, setMilestones] = useState<VerifiedMilestone[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void fetchWithSession(`${apiUrl}/api/worlds/achievements`, { signal: controller.signal })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error("Milestones unavailable");
        setMilestones(Array.isArray(data.achievements) ? data.achievements : []);
      })
      .catch(() => {
        if (!controller.signal.aborted) setUnavailable(true);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoaded(true);
      });
    return () => controller.abort();
  }, [apiUrl]);

  return (
    <section className="karya-milestones" aria-label="Verified progress">
      <h2>Verified milestones</h2>
      {!loaded ? <p>Loading progress…</p> : unavailable ? <p>Progress is unavailable right now.</p> : milestones.length ? (
        <ol>
          {milestones.map((milestone) => (
            <li key={milestone.id}>
              <span aria-hidden="true" />
              <div>
                <strong>{milestone.landmark_name}</strong>
                <p>{milestone.objective || milestone.world_name}</p>
                <time dateTime={milestone.completed_at}>{new Date(milestone.completed_at).toLocaleDateString()}</time>
              </div>
            </li>
          ))}
        </ol>
      ) : <p>Completed milestones will appear here after an outcome is verified.</p>}
    </section>
  );
}

function ContextualSuggestionCard({ suggestion, apiUrl, onUpdated }: { suggestion: ContextualSuggestion; apiUrl: string; onUpdated: (status: ContextualSuggestion["status"], message: string, proposal?: ContextualActionProposal | null) => void }) {
  const [busy, setBusy] = useState(false);
  const decide = async (status: "approved" | "dismissed") => {
    setBusy(true);
    try {
      const response = await fetchWithSession(`${apiUrl}/api/contextual/suggestions/${suggestion.id}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision: status }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not record that decision.");
      const proposal = data.action_proposal as ContextualActionProposal | null;
      const message = status === "dismissed" ? "Suggestion dismissed." : proposal?.status === "unsupported" ? proposal.proposal.unsupported_reason || "That capability is not implemented." : proposal?.status === "needs_clarification" ? (proposal.proposal.required_clarification || []).join(" ") : proposal?.status === "proposed" ? "I prepared a task action proposal. This approval did not create the task." : "Suggestion approved for discussion. No domain record or external action was changed.";
      onUpdated(status, message, proposal);
    } catch (err) { onUpdated(suggestion.status, err instanceof Error ? err.message : "Could not record that decision."); }
    finally { setBusy(false); }
  };
  return <section className="mt-4 rounded-xl border border-violet-400/20 bg-violet-500/[0.06] p-4" aria-label="Email suggestion">
    <p className="text-xs font-medium uppercase tracking-wide text-violet-300">Email suggestion</p>
    {suggestion.status === "proposed" ? <div className="mt-3 flex gap-2"><button type="button" disabled={busy} onClick={() => void decide("approved")} className="rounded-lg bg-violet-500 px-3 py-2 text-xs text-white disabled:opacity-50">Approve suggestion</button><button type="button" disabled={busy} onClick={() => void decide("dismissed")} className="rounded-lg border border-white/10 px-3 py-2 text-xs text-zinc-300 disabled:opacity-50">Dismiss</button></div> : <p className="mt-2 text-xs text-zinc-400">{suggestion.status === "approved" ? "Approved" : "Dismissed"}</p>}
  </section>;
}

function ContextualActionProposalCard({ proposal, apiUrl, onUpdated }: { proposal: ContextualActionProposal; apiUrl: string; onUpdated: (proposal: ContextualActionProposal) => void }) {
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState("");
  const clarificationField = proposal.domain === "reminders" ? "scheduled_at" : proposal.domain === "goals_and_planning" ? "available_time" : proposal.domain === "social_content" ? "platform" : proposal.domain === "email" ? ((proposal.proposal.required_clarification || []).some((question) => question.toLowerCase().includes("account")) ? "email" : "instruction") : "instruction";
  const submit = async (path: "authorize" | "clarification") => {
    setBusy(true);
    try {
      const response = await fetchWithSession(`${apiUrl}/api/contextual/action-proposals/${proposal.id}/${path}`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: path === "clarification" ? JSON.stringify({ answers: { [clarificationField]: answer } }) : undefined,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not update this proposal.");
      onUpdated(data.action_proposal);
    } catch (err) { onUpdated({ ...proposal, proposal: { ...proposal.proposal, unsupported_reason: err instanceof Error ? err.message : "Could not update this proposal." } }); }
    finally { setBusy(false); }
  };
  return <section className="mt-3 rounded-xl border border-sky-400/15 bg-sky-400/[0.04] p-4" aria-label="Domain action proposal">
    <p className="text-xs font-medium uppercase tracking-wide text-sky-300">{proposal.domain.replaceAll("_", " ")} proposal</p>
    <p className="mt-2 text-sm text-zinc-200">{proposal.proposal.summary}</p>
    {proposal.status === "needs_clarification" && <div className="mt-3 space-y-2">{proposal.proposal.required_clarification?.map((question) => <p key={question} className="text-xs text-zinc-400">{question}</p>)}<div className="flex gap-2"><input aria-label="Clarification" value={answer} onChange={(event) => setAnswer(event.target.value)} className="min-w-0 flex-1 rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm" /><button type="button" disabled={busy || !answer.trim()} onClick={() => void submit("clarification")} className="rounded-lg border border-white/10 px-3 py-2 text-xs text-zinc-200 disabled:opacity-40">Add details</button></div></div>}
    {proposal.status === "proposed" && <div className="mt-3"><p className="text-xs text-zinc-400">This is separate from approving the suggestion. Authorizing records approval for this domain proposal.</p><button type="button" disabled={busy} onClick={() => void submit("authorize")} className="mt-2 rounded-lg border border-sky-400/20 px-3 py-2 text-xs text-sky-300 disabled:opacity-40">Authorize this proposal</button></div>}
    {proposal.status === "authorized" && <p className="mt-3 text-xs text-amber-300">Action authorization recorded. This proposal has not executed; its domain executor is not connected to this orchestration flow.</p>}
    {proposal.status === "unsupported" && <p className="mt-3 text-xs text-amber-300">{proposal.proposal.unsupported_reason}</p>}
    {proposal.proposal.unsupported_reason && proposal.status !== "unsupported" && <p className="mt-2 text-xs text-amber-300">{proposal.proposal.unsupported_reason}</p>}
    {proposal.status === "discussion" && <p className="mt-2 text-xs text-zinc-400">Continue discussing this with DoIt Buddy; no action is proposed.</p>}
  </section>;
}
interface TaskPlan {
  id: string;
  title: string;
  objective: string;
  steps: string[];
  priority: "low" | "medium" | "high" | "urgent";
  due_at: string | null;
  available_time?: string | null;
  status: "proposed" | "approved" | "dismissed";
}

function TaskPlanCard({
  plan,
  apiUrl,
  conversationId,
  onUpdated,
}: {
  plan: TaskPlan;
  apiUrl: string;
  conversationId: string | null;
  onUpdated: (plan: TaskPlan) => void;
}) {
  const [draft, setDraft] = useState(plan);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const update = (changes: Partial<TaskPlan>) => {
    setDraft((current) => ({ ...current, ...changes }));
  };
  const approve = async () => {
    if (!conversationId) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetchWithSession(
        `${apiUrl}/api/conversations/${conversationId}/quests/${plan.id}/approve`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: draft.title,
            objective: draft.objective,
            steps: draft.steps,
            priority: draft.priority,
            due_at: draft.due_at,
          }),
        }
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not approve this task plan.");
      onUpdated({ ...draft, status: "approved" });
      emitCompanionEvent({ type: "SUCCESS" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not approve this task plan.");
    } finally {
      setSaving(false);
    }
  };
  const dismiss = async () => {
    if (!conversationId) return;
    setSaving(true);
    setError("");
    try {
      const response = await fetchWithSession(
        `${apiUrl}/api/conversations/${conversationId}/quests/${plan.id}/dismiss`,
        { method: "POST" }
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not dismiss this task plan.");
      onUpdated({ ...draft, status: "dismissed" });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not dismiss this task plan.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="mt-4 rounded-xl border border-violet-400/20 bg-violet-500/[0.06] p-4" aria-label="Task plan proposal">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-medium text-violet-200">Task plan</h3>
        {draft.status === "approved" && <span className="text-xs text-emerald-300">Added to your list</span>}
        {draft.status === "dismissed" && <span className="text-xs text-zinc-500">Not added</span>}
      </div>
      <div className="space-y-3">
        <label className="block text-xs text-zinc-400">Title
          <input value={draft.title} disabled={draft.status !== "proposed"} onChange={(event) => update({ title: event.target.value })} className="mt-1 w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm text-white" />
        </label>
        <label className="block text-xs text-zinc-400">Objective
          <textarea value={draft.objective} disabled={draft.status !== "proposed"} onChange={(event) => update({ objective: event.target.value })} rows={2} className="mt-1 w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm text-white" />
        </label>
        <label className="block text-xs text-zinc-400">Suggested steps
          <textarea value={draft.steps.join("\n")} disabled={draft.status !== "proposed"} onChange={(event) => update({ steps: event.target.value.split("\n") })} rows={3} className="mt-1 w-full rounded-lg border border-white/10 bg-black/20 px-3 py-2 text-sm text-white" />
        </label>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <label className="text-xs text-zinc-400">Priority
            <select value={draft.priority} disabled={draft.status !== "proposed"} onChange={(event) => update({ priority: event.target.value as TaskPlan["priority"] })} className="mt-1 w-full rounded-lg border border-white/10 bg-[#17151f] px-3 py-2 text-sm text-white">
              <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option><option value="urgent">Urgent</option>
            </select>
          </label>
          <label className="text-xs text-zinc-400">Optional deadline
            <input type="date" value={draft.due_at ? draft.due_at.slice(0, 10) : ""} disabled={draft.status !== "proposed"} onChange={(event) => update({ due_at: event.target.value ? new Date(`${event.target.value}T12:00:00`).toISOString() : null })} className="mt-1 w-full rounded-lg border border-white/10 bg-[#17151f] px-3 py-2 text-sm text-white" />
          </label>
        </div>
      </div>
      {error && <p className="mt-3 text-xs text-red-300">{error}</p>}
      {draft.status === "proposed" && (
        <div className="mt-4 flex gap-2">
          <button type="button" disabled={saving} onClick={() => void approve()} className="rounded-lg bg-violet-500 px-3 py-2 text-xs font-medium text-white disabled:opacity-50">{saving ? "Adding…" : "Approve and add"}</button>
          <button type="button" disabled={saving} onClick={() => void dismiss()} className="rounded-lg border border-white/10 px-3 py-2 text-xs text-zinc-300 disabled:opacity-50">Not now</button>
        </div>
      )}
    </section>
  );
}

interface TaskItem {
  id: string; description: string; status: "pending" | "in_progress" | "completed";
  priority: string; due_at: string | null; task_title: string; steps: string[];
}

function ChooseTask({ apiUrl, onGuide }: { apiUrl: string; onGuide: (text: string) => void }) {
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [counts, setCounts] = useState({ completed: 0, remaining: 0, in_progress: 0 });
  const [recommendedTaskId, setRecommendedTaskId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetchWithSession(`${apiUrl}/api/tasks/choose`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not load your tasks.");
      setTasks(data.tasks.map((task: Omit<TaskItem, "task_title"> & { quest_title: string }) => ({ ...task, task_title: task.quest_title }))); setCounts(data.counts); setRecommendedTaskId(data.recommended_task_id); setError("");
    } catch (err) { setError(err instanceof Error ? err.message : "Could not load your tasks."); }
    finally { setLoading(false); }
  }, [apiUrl]);
  useEffect(() => {
    const initialLoad = window.setTimeout(() => { void refresh(); }, 0);
    return () => window.clearTimeout(initialLoad);
  }, [refresh]);
  const start = async (task: TaskItem) => {
    try {
      const response = await fetchWithSession(`${apiUrl}/api/tasks/${task.id}/start`, { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not start this task.");
      await refresh();
      onGuide(`Help me take the next step on this task: ${task.description}`);
    } catch (err) { setError(err instanceof Error ? err.message : "Could not start this task."); }
  };
  return <section className="karya-task-list" aria-label="Choose your task">
    <div className="flex flex-wrap items-baseline justify-between gap-3">
      <div><p className="text-xs uppercase tracking-wider text-violet-300">Choose your task</p><h2 className="mt-1 text-lg text-white">What would you like to get done?</h2></div>
      {tasks.length > 0 && <dl className="flex gap-4 text-xs text-zinc-500"><div><dt className="inline">Completed </dt><dd className="inline text-zinc-300">{counts.completed}</dd></div><div><dt className="inline">Remaining </dt><dd className="inline text-zinc-300">{counts.remaining}</dd></div><div><dt className="inline">In progress </dt><dd className="inline text-zinc-300">{counts.in_progress}</dd></div></dl>}
    </div>
    {loading && !tasks.length ? <p className="mt-4 text-sm text-zinc-500">Loading your tasks…</p> : error && !tasks.length ? <p className="mt-4 text-sm text-rose-300">{error}</p> : tasks.length ? <div className="mt-4 space-y-2">{tasks.map((task) => <article key={task.id} className="rounded-xl border border-white/[0.08] bg-black/10 p-3 sm:flex sm:items-center sm:justify-between sm:gap-4"><div className="min-w-0"><p className="text-xs text-violet-300">{task.task_title} · {task.status === "in_progress" ? "In progress" : task.status === "completed" ? "Completed" : "Remaining"}{task.id === recommendedTaskId ? " · Suggested by priority and deadline" : ""}</p><p className="mt-1 text-sm text-zinc-200">{task.description}</p><p className="mt-1 text-xs text-zinc-500">{task.priority} priority{task.due_at ? ` · Due ${new Date(task.due_at).toLocaleDateString()}` : ""} · {task.steps.length} approved step{task.steps.length === 1 ? "" : "s"}</p></div>{task.status !== "completed" && <button type="button" disabled={loading} onClick={() => void start(task)} className="mt-3 shrink-0 rounded-lg bg-violet-500/15 px-3 py-2 text-xs text-violet-200 hover:bg-violet-500/25 disabled:opacity-50 sm:mt-0">{task.status === "in_progress" ? "Resume with DoIt Buddy" : "Start with DoIt Buddy"}</button>}</article>)}</div> : <div className="mt-4 rounded-xl border border-white/[0.08] bg-black/10 p-4 sm:flex sm:items-center sm:justify-between sm:gap-4"><div><p className="text-sm font-medium text-zinc-200">Nothing on your task list yet.</p><p className="mt-1 text-sm text-zinc-500">Tell me what you’d like to get done. I’ll help turn it into a practical plan. Your tasks will appear here after you approve a task plan.</p></div><button type="button" disabled={loading} onClick={() => onGuide("I'd like to get something done. Help me turn it into a practical plan.")} className="mt-3 shrink-0 rounded-lg bg-violet-500/15 px-3 py-2 text-xs text-violet-200 hover:bg-violet-500/25 disabled:opacity-50 sm:mt-0">Start a conversation</button></div>}
    {error && <p className="mt-3 text-xs text-rose-300">{error}</p>}
  </section>;
}
interface Recommendation {
  id: string;
  task_id: string;
  event_type: string;
  title: string;
  message: string;
  priority: string;
  urgency: string;
  intervention_type: string | null;
  suggested_action: string | null;
  status: string;
  detected_at: string;
  available_at: string;
  created_at: string;
  updated_at: string;
}

interface RecommendationResponse {
  success: boolean;
  recommendations: Recommendation[];
}
const API_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

const suggestions = [
  "What's on my list?",
  "What should I focus on today?",
  "Help me think through a goal",
];

let conversationInitialization: Promise<{ id: string; messages: ChatMessage[] }> | null = null;

export function CompanionApp({ demoMode = false }: { demoMode?: boolean }) {
  const [apiStatus, setApiStatus] = useState("Checking...");
  const [description, setDescription] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [showOpeningGreeting, setShowOpeningGreeting] = useState(true);
  const [greetingSpeechStatus, setGreetingSpeechStatus] = useState<GreetingSpeechState>("idle");
  const [conversationEnded, setConversationEnded] = useState(false);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversationMenuOpen, setConversationMenuOpen] = useState(false);
  const [clearDialogOpen, setClearDialogOpen] = useState(false);
  const [clearingConversation, setClearingConversation] = useState(false);
  const [googleNotice, setGoogleNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [failedTurn, setFailedTurn] = useState<{ content: string; languageCode?: string; requestId: string; optimisticUserId: string } | null>(null);

  const [recommendations, setRecommendations] = useState<Recommendation[]>([]);
  const [recommendationLoading, setRecommendationLoading] = useState(false);
  const [recommendationError, setRecommendationError] = useState("");
  const [recommendationActionId, setRecommendationActionId] = useState<string | null>(null);

  const router = useRouter();
  const conversationIdRef = useRef<string | null>(null);
  const restoredConversationMessagesRef = useRef<ChatMessage[] | null>(null);
  const openingStartedRef = useRef(false);
  const openingSpeechKeyRef = useRef(openingSpeechKey());
const activeAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const connected = params.get("google_connected");
    if (params.has("google_connected")) {
      params.delete("google_connected"); params.delete("email"); params.delete("reason");
      window.history.replaceState({}, "", `${window.location.pathname}${params.size ? `?${params}` : ""}`);
    }
    if (connected === "1") {
      void fetchWithSession(`${API_URL}/auth/google/status`, { cache: "no-store" })
        .then((response) => response.json())
        .then((data) => {
          const email = data.connected === true ? data.accounts?.[0]?.email : undefined;
          setGoogleNotice(email ? `Google connected · ${email}` : "Google connection could not be confirmed. Please reconnect.");
        })
        .catch(() => setGoogleNotice("Google connection could not be confirmed. Please reconnect."));
    } else if (connected === "0") {
      // Reflect the OAuth redirect result in the UI.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setGoogleNotice("Google connection could not be completed. Please try again.");
    }
  }, [API_URL]);

  useEffect(() => {
    if (!googleNotice) return;
    const timer = window.setTimeout(() => setGoogleNotice(""), 8000);
    return () => window.clearTimeout(timer);
  }, [googleNotice]);

  useEffect(() => {
    const checkBackend = async () => {
      try {
        const response = await fetchWithSession(`${API_URL}/health`);

        if (!response.ok) throw new Error("Backend unavailable");

        const data = await response.json();

        setApiStatus(
          data.status === "healthy" ? "Connected" : "Unavailable"
        );
      } catch {
        setApiStatus("Disconnected");
      }
    };

    checkBackend();
  }, [API_URL]);

const loadRecommendations = useCallback(async () => {
  try {
    setRecommendationLoading(true);

    const response = await fetchWithSession(
      `${API_URL}/api/recommendations/?status=pending`
    );

    if (!response.ok) {
      throw new Error("Unable to load recommendations.");
    }

    const data: RecommendationResponse = await response.json();

    setRecommendations(data.recommendations);
    setRecommendationError("");
  } catch (err) {
    setRecommendationError(
      err instanceof Error
        ? err.message
        : "Unable to load recommendations."
    );
  } finally {
    setRecommendationLoading(false);
  }
}, [API_URL]);

useEffect(() => {
  const initialLoad = window.setTimeout(() => {
    void loadRecommendations();
  }, 0);

  const interval = setInterval(() => {
    void loadRecommendations();
  }, 30_000);

  return () => {
    window.clearTimeout(initialLoad);
    clearInterval(interval);
  };
}, [loadRecommendations]);

const handleRecommendationAction = async (
  recommendationId: string,
  action: "approve" | "dismiss" | "defer",
  deferUntil?: string
) => {
  try {
    setRecommendationActionId(recommendationId);
    setRecommendationError("");

    const body =
      action === "defer"
        ? { until: deferUntil ?? new Date().toISOString() }
        : undefined;

    const response = await fetchWithSession(
      `${API_URL}/api/recommendations/${recommendationId}/${action}`,
      {
        method: "POST",
        headers: body
          ? { "Content-Type": "application/json" }
          : undefined,
        body: body ? JSON.stringify(body) : undefined,
      }
    );

    const data = await response.json();

    if (!response.ok) {
      throw new Error(
        data.detail || "Unable to update recommendation."
      );
    }

    await loadRecommendations();
  } catch (err) {
    setRecommendationError(
      err instanceof Error
        ? err.message
        : "Recommendation action failed."
    );
  } finally {
    setRecommendationActionId(null);
  }
};


const [recording, setRecording] = useState(false);
const [transcribing, setTranscribing] = useState(false);
const [transcript, setTranscript] = useState("");
const [voiceError, setVoiceError] = useState("");
const [voiceSession, setVoiceSession] = useState<VoiceSessionContext>(initialVoiceSessionContext);

const mediaRecorderRef = useRef<MediaRecorder | null>(null);
const mediaStreamRef = useRef<MediaStream | null>(null);
const audioChunksRef = useRef<Blob[]>([]);
const recordingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
const microphoneMeterRef = useRef<AudioLevelMonitor | null>(null);
const startingRecordingRef = useRef(false);
const [requestGate] = useState(() => createRequestGate());
const conversationGenerationRef = useRef(0);
const activeRequestAbortRef = useRef<AbortController | null>(null);
const voiceControllerRef = useRef<AutonomousVoiceController | null>(null);
const sendTurnRef = useRef<
  (
    transcript: string,
    languageCode: string | undefined,
    signal: AbortSignal,
    callbacks: StreamTurnCallbacks,
  ) => Promise<{ hasAudio: boolean; orbExpression?: string | null }>
>(async () => ({ hasAudio: false }));
const lastVoiceStateRef = useRef<VoiceSessionContext["state"]>(initialVoiceSessionContext.state);

useEffect(() => () => {
  conversationGenerationRef.current += 1;
  requestGate.cancel();
  voiceControllerRef.current?.dispose();
  voiceControllerRef.current = null;
  activeRequestAbortRef.current?.abort();
  if (recordingTimeoutRef.current) window.clearTimeout(recordingTimeoutRef.current);
  microphoneMeterRef.current?.dispose();
  mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
  activeAudioRef.current?.pause();
}, [requestGate]);

const ensureConversation = async () => {
  if (conversationIdRef.current) return conversationIdRef.current;
  if (!conversationInitialization) {
    const initialization = (async () => {
      const savedId = window.sessionStorage.getItem("doit.conversationId");
      if (savedId) {
        const historyResponse = await fetchWithSession(`${API_URL}/api/conversations/${savedId}/messages`);
        if (historyResponse.ok) {
          const history = await historyResponse.json();
          const messages: ChatMessage[] = history.messages.map((message: ChatMessage) => ({
            id: message.id,
            role: message.role,
            content: message.content,
            taskPlan: message.metadata?.quest_proposal ?? null,
            contextualSuggestion: message.metadata?.contextual_suggestion ?? null,
            contextualActionProposal: message.metadata?.contextual_action_proposal ?? null,
            metadata: message.metadata,
          }));
          return { id: savedId, messages };
        }
        window.sessionStorage.removeItem("doit.conversationId");
      }

      const response = await fetchWithSession(`${API_URL}/api/conversations/`, { method: "POST" });
      const data = await response.json();
      if (!response.ok || !data.success) throw new Error(data.detail || "Unable to start a conversation.");
      const id = data.conversation.id as string;
      window.sessionStorage.setItem("doit.conversationId", id);
      return { id, messages: [] };
    })();
    conversationInitialization = initialization;
  }

  const pendingInitialization = conversationInitialization;
  try {
    const initialized = await pendingInitialization;
    conversationIdRef.current = initialized.id;
    restoredConversationMessagesRef.current = initialized.messages;
    setConversationId(initialized.id);
    setMessages(initialized.messages);
    return initialized.id;
  } finally {
    if (conversationInitialization === pendingInitialization) conversationInitialization = null;
  }
};

const speakOpeningGreeting = (key: string) => {
  setGreetingSpeechStatus("loading");
  void openingSpeechOnce(key, async () => {
    const response = await fetchWithSession(`${API_URL}/api/speech/synthesize`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: ENGLISH_OPENING_GREETING, language_code: "en-IN" }),
    });
    const data = await response.json();
    if (!response.ok || !data.success || !data.audio_base64) {
      throw new Error(data.error || "Greeting audio is temporarily unavailable.");
    }
    return data.audio_base64 as string;
  }).then(async (audioBase64) => {
    if (openingSpeechState(key) === "cancelled") return;
    const audio = openingAudioFor(key, audioBase64);
    activeAudioRef.current = prepareGreetingAudio(activeAudioRef.current, audio);
    audio.onplay = () => {
      emitCompanionEvent({ type: "SPEAKING" });
      setGreetingSpeechStatus("playing");
    };
    audio.onpause = () => {
      if (!audio.ended) emitCompanionEvent({ type: "INTERRUPTED" });
    };
    audio.onended = () => emitCompanionEvent({ type: "IDLE" });
    const state = await attemptOpeningPlaybackOnce(key, audio);
    setGreetingSpeechStatus(state);
  }).catch(() => {
    setGreetingSpeechStatus("unavailable");
  });
};

useEffect(() => {
  if (openingStartedRef.current) return;
  openingStartedRef.current = true;
  void (async () => {
    try {
      const savedId = window.sessionStorage.getItem("doit.conversationId");
      const speechKey = openingSpeechKeyRef.current;
      speakOpeningGreeting(speechKey);
      if (savedId && window.sessionStorage.getItem(`doit.conversationStarted.${savedId}`) === "true") {
        setShowOpeningGreeting(false);
      }
      const id = await ensureConversation();
      const history = restoredConversationMessagesRef.current ?? [];
      setShowOpeningGreeting(shouldShowOpeningGreeting(history));
      if (window.sessionStorage.getItem(`doit.conversationEnded.${id}`) === "true") setConversationEnded(true);
    } catch (err) {
      // The welcome is a frontend experience and remains visible without the API.
      setShowOpeningGreeting(true);
      setError(err instanceof Error ? err.message : "Could not start the conversation.");
      emitCompanionEvent({ type: "ERROR" });
    }
  })();
}, [ensureConversation, speakOpeningGreeting]);

const analyzeEmailInCompanion = async (_email: string, messageId: string) => {
  setShowOpeningGreeting(false);
  cancelOpeningPlayback(openingSpeechKeyRef.current);
  setLoading(true); setError(""); emitCompanionEvent({ type: "THINKING" });
  try {
    const activeConversationId = await ensureConversation();
    const response = await fetchWithSession(`${API_URL}/api/gmail/messages/${encodeURIComponent(messageId)}/analyze?conversation_id=${encodeURIComponent(activeConversationId)}`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not analyze this email.");
    const assistant = data.assistant_message;
    if (assistant) setMessages((current) => [...current, { id: assistant.id, role: "assistant", content: assistant.content, audioBase64: data.speech?.audio_base64, speechError: data.speech?.error, contextualSuggestion: assistant.metadata?.contextual_suggestion ?? null, metadata: assistant.metadata }]);
    if (data.speech?.error) emitCompanionEvent({ type: "ERROR" });
    else if (!data.speech?.audio_base64) emitCompanionEvent({ type: "IDLE" });
  } finally { setLoading(false); }
};

interface SendMessageOptions {
  signal?: AbortSignal;
  managedPlayback?: boolean;
  onAudioSegment?: (audioBase64: string) => void;
  requestId?: string;
  optimisticUserId?: string;
}

const sendMessage = async (
  content: string,
  languageCode?: string,
  options?: SendMessageOptions,
): Promise<{ hasAudio: boolean; orbExpression?: string | null }> => {
  const trimmedContent = content.trim();
  const managedPlayback = Boolean(options?.managedPlayback);
  const attemptId = crypto.randomUUID();
  if (!trimmedContent || conversationEnded) {
    return { hasAudio: false };
  }
  if ((!managedPlayback && loading) || !requestGate.begin(attemptId)) {
    return { hasAudio: false };
  }

  const requestId = options?.requestId ?? crypto.randomUUID();
  const optimisticUserId = options?.optimisticUserId ?? crypto.randomUUID();
  let activeUserMessageId = optimisticUserId;
  const requestGeneration = conversationGenerationRef.current;
  const requestIsCurrent = () => isRequestGenerationCurrent(requestGeneration, conversationGenerationRef.current);
  if (!managedPlayback) {
    activeRequestAbortRef.current?.abort();
  }
  const timedAbort = createTimedAbortController(DEFAULT_STREAM_TIMEOUT_MS, options?.signal);
  activeRequestAbortRef.current = { abort: () => timedAbort.abort() } as AbortController;
  const turnStarted = performance.now();

  setShowOpeningGreeting(false);
  cancelOpeningPlayback(openingSpeechKeyRef.current);
  setLoading(true);
  setError("");
  if (!options?.requestId) setFailedTurn(null);
  setVoiceError("");
  if (activeAudioRef.current && !activeAudioRef.current.paused) {
    activeAudioRef.current.pause();
    activeAudioRef.current.currentTime = 0;
  }

  // Show user input immediately before waiting on conversation init or network.
  const streamingAssistantId = crypto.randomUUID();
  setDescription("");
  setMessages((current) => [
    ...current.map((message) => ({ ...message, audioBase64: null, audioSegments: undefined })),
    ...(options?.optimisticUserId ? [] : [{ id: optimisticUserId, role: "user" as const, content: trimmedContent }]),
  ]);
  if (!managedPlayback) {
    emitCompanionEvent({ type: "THINKING" });
  }

  let assistantInserted = false;
  let receivedAudioSegment = false;
  let receivedDone = false;
  let finalExpression: string | null | undefined = null;

  const ensureAssistantMessage = () => {
    if (assistantInserted) return;
    assistantInserted = true;
    setMessages((current) => [
      ...current,
      {
        id: streamingAssistantId,
        role: "assistant",
        content: "",
        audioSegments: managedPlayback ? undefined : [],
        streamComplete: false,
      },
    ]);
  };

  try {
    const activeConversationId = await ensureConversation();
    if (!requestIsCurrent()) return { hasAudio: false };
    window.sessionStorage.setItem(`doit.conversationStarted.${activeConversationId}`, "true");
    // Re-append optimistic message only if ensureConversation replaced history on first load.
    setMessages((current) => {
      if (current.some((message) => message.id === optimisticUserId)) return current;
      return [
        ...current.map((message) => ({ ...message, audioBase64: null, audioSegments: undefined })),
        { id: optimisticUserId, role: "user", content: trimmedContent },
      ];
    });

    // Route only explicit capability-shaped turns. The backend returns
    // handled=false without persisting a message when this is ordinary chat.
    const lastAssistantMessage = [...messages].reverse().find((message) => message.role === "assistant");
    const lastAssistantCapability = lastAssistantMessage?.metadata?.capability;
    const capabilityFollowUp = Boolean(
      (lastAssistantCapability?.type === "email_summary" && /\b(?:second|2nd|tell me more|more about it|that one)\b|(?:دوسرا|اس کے بارے میں)/i.test(trimmedContent)) ||
      (lastAssistantCapability?.type === "email_summary" && /\b(?:would you like|want me to|should i)\b.{0,50}\b(?:draft|write|prepare)\b.{0,30}\b(?:reply|response)\b/i.test(lastAssistantMessage?.content ?? "") && /^(?:yes|yeah|yep|sure|please do|go ahead|haan|han|جی|ہاں|हाँ|हां)[.! ]*$/i.test(trimmedContent)) ||
      (lastAssistantCapability?.type === "email_draft" && /\b(?:revise|rewrite|edit|shorten|expand|make it)\b|(?:دوبارہ لکھ|مختصر کرو)/i.test(trimmedContent))
    );
    if (capabilityFollowUp || /(?:youtube\.com\/watch|youtu\.be\/|\b(?:youtube|video|वीडियो|ویڈیو|gmail|emails?|inbox|mails?|instagram|facebook|threads|captions?|social posts?|posts?)\b|(?:ईमेल|मेल|ای میل|میل|پوسٹ|कैپ्शन))/i.test(trimmedContent)) {
      const capabilityResponse = await fetchWithSession(`${API_URL}/api/assistant/message`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: timedAbort.signal,
        body: JSON.stringify({
          conversation_id: activeConversationId,
          request_id: requestId,
          content: trimmedContent,
          ...(languageCode ? { language_code: languageCode } : {}),
        }),
      });
      if (!requestIsCurrent()) return { hasAudio: false };
      timedAbort.reset();
      const capabilityData = await capabilityResponse.json();
      if (!capabilityResponse.ok) {
        throw new Error(capabilityData.detail || "DoIt Buddy could not complete that request.");
      }
      if (capabilityData.handled) {
        const assistant = capabilityData.assistant_message as ChatMessage;
        const audioBase64 = capabilityData.speech?.audio_base64 as string | null | undefined;
        setMessages((current) => [
          ...current.map((item) => item.id === optimisticUserId && capabilityData.user_message
            ? { ...item, id: capabilityData.user_message.id }
            : item),
          {
            ...assistant,
            role: "assistant",
            audioBase64: managedPlayback ? null : audioBase64,
            metadata: assistant.metadata,
            speechError: capabilityData.speech?.error ?? null,
          },
        ]);
        if (capabilityData.user_message?.id) activeUserMessageId = capabilityData.user_message.id;
        if (audioBase64 && managedPlayback) options?.onAudioSegment?.(audioBase64);
        if (!managedPlayback) {
          if (audioBase64) emitCompanionEvent({ type: "SPEAKING" });
          else if (capabilityData.speech?.error) emitCompanionEvent({ type: "ERROR" });
          else emitCompanionEvent({ type: "IDLE" });
        }
        return { hasAudio: Boolean(audioBase64) };
      }
    }

    console.info("[doit:voice] conversation_request", {
      url: `${API_URL}/api/conversations/${activeConversationId}/messages/stream`,
      languageCode: languageCode ?? null,
      managedPlayback,
    });
    const response = await fetchWithSession(
      `${API_URL}/api/conversations/${activeConversationId}/messages/stream`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: timedAbort.signal,
        body: JSON.stringify({
          content: trimmedContent,
          request_id: requestId,
          ...(languageCode ? { language_code: languageCode } : {}),
        }),
      }
    );
    timedAbort.reset();
    console.info("[doit:voice] conversation_response", {
      status: response.status,
      ok: response.ok,
      contentType: response.headers.get("content-type"),
    });

    if (!response.ok) {
      if (!shouldFallbackToNonStreaming(response.status)) {
        const errorBody = await response.json().catch(() => null) as { detail?: string } | null;
        throw new Error(errorBody?.detail || `DoIt Buddy could not respond (HTTP ${response.status}).`);
      }
      const fallbackAbort = createTimedAbortController(DEFAULT_FALLBACK_TIMEOUT_MS, options?.signal);
      try {
        const fallbackResponse = await fetchWithSession(
          `${API_URL}/api/conversations/${activeConversationId}/messages`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            signal: fallbackAbort.signal,
            body: JSON.stringify({
              content: trimmedContent,
              request_id: requestId,
              ...(languageCode ? { language_code: languageCode } : {}),
            }),
          }
        );
        const data = await fallbackResponse.json();
        if (!requestIsCurrent()) return { hasAudio: false };
        if (!fallbackResponse.ok || !data.success) {
          throw new Error(data.detail || "DoIt Buddy could not respond. Please try again.");
        }

        const fallbackAudio = data.speech?.audio_base64 as string | null | undefined;
        finalExpression = data.assistant_message.metadata?.orb_expression;
        setMessages((current) => [
          ...current,
          {
            id: data.assistant_message.id,
            role: "assistant",
            content: data.assistant_message.content,
            audioBase64: managedPlayback ? null : fallbackAudio,
            streamComplete: true,
            speechError: data.speech?.error,
            orbExpression: finalExpression,
            taskPlan: data.assistant_message.metadata?.quest_proposal ?? null,
            contextualSuggestion: data.assistant_message.metadata?.contextual_suggestion ?? null,
            contextualActionProposal: data.assistant_message.metadata?.contextual_action_proposal ?? null,
            metadata: data.assistant_message.metadata,
          },
        ]);
        if (fallbackAudio && managedPlayback) {
          receivedAudioSegment = true;
          options?.onAudioSegment?.(fallbackAudio);
        } else if (!managedPlayback) {
          const expression = expressionEvent(finalExpression);
          if (expression && !fallbackAudio) emitCompanionEvent(expression);
          else if (data.speech?.error) emitCompanionEvent({ type: "ERROR" });
          else if (!fallbackAudio) emitCompanionEvent({ type: "IDLE" });
        }
        return { hasAudio: receivedAudioSegment, orbExpression: finalExpression };
      } catch (fallbackErr) {
        if (fallbackAbort.didTimeout()) {
          throw new Error("DoIt took too long to respond. Please try again.");
        }
        throw fallbackErr;
      } finally {
        fallbackAbort.cleanup();
      }
    }

    if (!response.body) {
      throw new Error("DoIt Buddy returned an empty response stream.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let firstTokenLogged = false;
    let firstAudioLogged = false;

    const handleEvent = (eventName: string, rawData: string) => {
      if (!requestIsCurrent()) return;
      if (!rawData) return;
      const payload = JSON.parse(rawData) as Record<string, unknown>;
      if (eventName === "meta") {
        const userMessage = payload.user_message as { id?: string } | undefined;
        if (userMessage?.id) {
          activeUserMessageId = userMessage.id;
          setMessages((current) => current.map((item) => item.id === optimisticUserId
            ? { ...item, id: userMessage.id!, metadata: { ...item.metadata, request_id: requestId } }
            : item));
        }
      } else if (eventName === "delta") {
        const text = typeof payload.text === "string" ? payload.text : "";
        if (!text) return;
        if (!firstTokenLogged) {
          firstTokenLogged = true;
          console.debug("doit.voice.first_text_ms", Math.round(performance.now() - turnStarted));
        }
        ensureAssistantMessage();
        setMessages((current) => current.map((item) =>
          item.id === streamingAssistantId
            ? { ...item, content: item.content + text }
            : item
        ));
      } else if (eventName === "audio") {
        const audioBase64 = typeof payload.audio_base64 === "string" ? payload.audio_base64 : "";
        if (!audioBase64) return;
        receivedAudioSegment = true;
        if (!firstAudioLogged) {
          firstAudioLogged = true;
          console.debug("doit.voice.first_audio_ms", Math.round(performance.now() - turnStarted));
        }
        if (managedPlayback) {
          options?.onAudioSegment?.(audioBase64);
        } else {
          ensureAssistantMessage();
          setMessages((current) => current.map((item) =>
            item.id === streamingAssistantId
              ? { ...item, audioSegments: [...(item.audioSegments ?? []), audioBase64] }
              : item
          ));
        }
      } else if (eventName === "done") {
        receivedDone = true;
        const assistant = payload.assistant_message as {
          id: string;
          content: string;
          metadata?: ChatMessage["metadata"];
        } | undefined;
        const speech = payload.speech as { error?: string | null } | undefined;
        finalExpression = assistant?.metadata?.orb_expression;
        ensureAssistantMessage();
        setMessages((current) => current.map((item) => {
          if (item.id !== streamingAssistantId) return item;
          return {
            ...item,
            id: assistant?.id ?? item.id,
            content: assistant?.content ?? item.content,
            streamComplete: true,
            speechError: speech?.error ?? null,
            orbExpression: finalExpression,
            taskPlan: assistant?.metadata?.quest_proposal ?? null,
            contextualSuggestion: assistant?.metadata?.contextual_suggestion ?? null,
            contextualActionProposal: assistant?.metadata?.contextual_action_proposal ?? null,
            metadata: assistant?.metadata,
          };
        }));
        console.debug("doit.voice.total_turn_ms", Math.round(performance.now() - turnStarted));
        if (!managedPlayback) {
          const expression = expressionEvent(finalExpression);
          if (expression && !receivedAudioSegment) emitCompanionEvent(expression);
          else if (speech?.error && !receivedAudioSegment) emitCompanionEvent({ type: "ERROR" });
          else if (!receivedAudioSegment) emitCompanionEvent({ type: "IDLE" });
        }
      } else if (eventName === "error") {
        throw new Error(typeof payload.detail === "string" ? payload.detail : "DoIt Buddy could not respond. Please try again.");
      }
    };

    const processSseBlock = (block: string) => {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length > 0) {
        if (eventName !== "delta") {
          console.info(`[doit:voice] sse_event:${eventName}`);
        }
        handleEvent(eventName, dataLines.join("\n"));
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      timedAbort.reset();
      buffer += decoder.decode(value, { stream: true }).replaceAll("\r\n", "\n");
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        processSseBlock(block);
      }
    }
    if (buffer.trim()) {
      processSseBlock(buffer);
    }

    if (!isSseTurnComplete(receivedDone)) {
      throw new Error("DoIt Buddy’s response ended early. Your message is saved; retry to continue.");
    }
    setFailedTurn(null);
    return { hasAudio: receivedAudioSegment, orbExpression: finalExpression };
  } catch (err) {
    if (!requestIsCurrent()) return { hasAudio: false };
    const failTurn = (message: string) => {
      setError(message);
      setFailedTurn({ content: trimmedContent, languageCode, requestId, optimisticUserId: activeUserMessageId });
      setMessages((current) => current.map((item) => item.id === streamingAssistantId
        ? { ...item, streamComplete: true, speechError: message }
        : item));
      if (!managedPlayback) emitCompanionEvent({ type: "ERROR" });
    };
    if (timedAbort.didTimeout()) {
      const timeoutError = new Error("DoIt Buddy took too long to respond. Please try again.");
      failTurn(timeoutError.message);
      if (managedPlayback) throw timeoutError;
      return { hasAudio: false };
    }
    if (err instanceof DOMException && err.name === "AbortError") {
      setMessages((current) => current.map((item) => item.id === streamingAssistantId
        ? { ...item, streamComplete: true }
        : item));
      if (!managedPlayback) {
        emitCompanionEvent({ type: "IDLE" });
      }
      return { hasAudio: false };
    }
    const failureMessage = err instanceof Error ? err.message : "DoIt Buddy could not respond. Please try again.";
    failTurn(failureMessage);
    if (managedPlayback) throw err;
    return { hasAudio: false };
  } finally {
    timedAbort.cleanup();
    if (requestGate.finish(attemptId)) {
      activeRequestAbortRef.current = null;
      if (requestIsCurrent()) setLoading(false);
    }
  }
};

useEffect(() => {
  sendTurnRef.current = (text, languageCode, signal, callbacks) =>
    sendMessage(text, languageCode, {
      signal,
      managedPlayback: true,
      onAudioSegment: callbacks.onAudioSegment,
    });
});

const getVoiceController = () => {
  if (voiceControllerRef.current) return voiceControllerRef.current;
  const controller = createAutonomousVoiceController({
    openMicrophone: () =>
      openBrowserMicrophone((level) => {
        emitCompanionEvent({ type: "AUDIO_LEVEL", level });
      }),
    createPlayback: () => createBrowserPlayback(),
    transcribe: async (blob, signal) => {
      const extension = blob.type.includes("mp4")
        ? "mp4"
        : blob.type.includes("ogg")
          ? "ogg"
          : "webm";
      const formData = new FormData();
      formData.append("file", blob, `recording.${extension}`);
      console.info("[doit:voice] transcribe_request", {
        url: `${API_URL}/api/voice/transcribe`,
        blobSize: blob.size,
        blobType: blob.type || "unknown",
        filename: `recording.${extension}`,
      });
      const sttAbort = createTimedAbortController(DEFAULT_STT_TIMEOUT_MS, signal);
      try {
        const response = await fetchWithSession(`${API_URL}/api/voice/transcribe`, {
          method: "POST",
          body: formData,
          signal: sttAbort.signal,
        });
        const data = await response.json();
        console.info("[doit:voice] transcribe_response", {
          status: response.status,
          ok: response.ok,
          languageCode: data.language_code ?? null,
          transcriptLength: typeof data.transcript === "string" ? data.transcript.length : 0,
        });
        if (!response.ok) {
          throw new Error(data.detail || "Unable to transcribe audio.");
        }
        return {
          transcript: typeof data.transcript === "string" ? data.transcript : "",
          language_code: data.language_code || undefined,
        };
      } catch (err) {
        if (sttAbort.didTimeout()) {
          throw new Error("Speech transcription timed out. Please try again.");
        }
        throw err;
      } finally {
        sttAbort.cleanup();
      }
    },
    sendTurn: (text, languageCode, signal, callbacks) =>
      sendTurnRef.current(text, languageCode, signal, callbacks),
    onStateChange: (nextContext) => {
      setVoiceSession(nextContext);
      if (lastVoiceStateRef.current !== nextContext.state) {
        lastVoiceStateRef.current = nextContext.state;
        emitCompanionEvent(voiceStateToCompanionEvent(nextContext.state));
      }
      if (nextContext.error) {
        setVoiceError(nextContext.error);
      }
    },
    onTranscript: (text) => {
      setTranscript(text);
    },
    onError: (message) => {
      setVoiceError(message);
    },
    onExpression: (orbExpression) => {
      const event = expressionEvent(orbExpression);
      if (event) emitCompanionEvent(event);
    },
    onDebug: (event, data) => {
      console.info(`[doit:voice] ${event}`, data ?? {});
    },
  });
  voiceControllerRef.current = controller;
  return controller;
};

const startVoiceMode = async () => {
  if (conversationEnded) return;
  if (recording) stopRecording();
  setShowOpeningGreeting(false);
  cancelOpeningPlayback(openingSpeechKeyRef.current);
  setVoiceError("");
  await getVoiceController().start();
};

const pauseVoiceMode = () => {
  voiceControllerRef.current?.pause();
};

const resumeVoiceMode = () => {
  voiceControllerRef.current?.resume();
};

const stopVoiceMode = () => {
  voiceControllerRef.current?.stop();
};

const logout = async () => {
  stopVoiceMode();
  cancelOpeningPlayback(openingSpeechKeyRef.current);
  if (activeAudioRef.current) {
    activeAudioRef.current.pause();
    activeAudioRef.current.currentTime = 0;
    activeAudioRef.current = null;
  }
  try {
    const response = await fetchWithSession(`${API_URL}/auth/session/logout`, { method: "POST" });
    if (!response.ok) throw new Error("Session logout failed.");
    window.sessionStorage.clear();
    router.push("/");
  } catch {
    setError("Could not end this session. Please try again.");
  }
};

const voiceModeActive =
  voiceSession.state === "LISTENING" ||
  voiceSession.state === "TRANSCRIBING" ||
  voiceSession.state === "PROCESSING" ||
  voiceSession.state === "SPEAKING";
const voiceModePaused = voiceSession.state === "PAUSED";

const stopRecording = () => {
  if (recordingTimeoutRef.current) {
    clearTimeout(recordingTimeoutRef.current);
    recordingTimeoutRef.current = null;
  }

  const recorder = mediaRecorderRef.current;

  if (recorder && recorder.state === "recording") {
    recorder.stop();
  }
};

const startRecording = async () => {
  if (startingRecordingRef.current || recording || transcribing || loading || conversationEnded) {
    return;
  }
  startingRecordingRef.current = true;
  setShowOpeningGreeting(false);
  cancelOpeningPlayback(openingSpeechKeyRef.current);
  activeRequestAbortRef.current?.abort();
  if (activeAudioRef.current && !activeAudioRef.current.paused) {
    activeAudioRef.current.pause();
    activeAudioRef.current.currentTime = 0;
  }
  activeAudioRef.current = null;
  try {
    setVoiceError("");
    setTranscript("");

    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      throw new Error("Voice recording is not supported in this browser.");
    }

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        channelCount: 1,
      },
    });

    mediaStreamRef.current = stream;

    const supportedTypes = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/mp4",
      "audio/ogg",
    ];

    const mimeType = supportedTypes.find((type) =>
      MediaRecorder.isTypeSupported(type)
    );

    const recorderOptions: MediaRecorderOptions = {
      ...(mimeType ? { mimeType } : {}),
      audioBitsPerSecond: 32_000,
    };
    const recorder = new MediaRecorder(stream, recorderOptions);

    mediaRecorderRef.current = recorder;
    audioChunksRef.current = [];

    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) {
        audioChunksRef.current.push(event.data);
      }
    };

    recorder.onerror = () => {
      setVoiceError("Audio recording failed.");
      setRecording(false);
      microphoneMeterRef.current?.dispose();
      microphoneMeterRef.current = null;
      emitCompanionEvent({ type: "ERROR" });

      stream.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
    };

    recorder.onstop = async () => {
      setRecording(false);
      microphoneMeterRef.current?.dispose();
      microphoneMeterRef.current = null;

      const audioBlob = new Blob(audioChunksRef.current, {
        type: recorder.mimeType || "audio/webm",
      });

      stream.getTracks().forEach((track) => track.stop());
      mediaStreamRef.current = null;
      mediaRecorderRef.current = null;

      if (!audioBlob.size) {
        setVoiceError("No audio was recorded.");
        emitCompanionEvent({ type: "IDLE" });
        return;
      }

      emitCompanionEvent({ type: "THINKING" });

      const extension = audioBlob.type.includes("mp4")
        ? "mp4"
        : audioBlob.type.includes("ogg")
          ? "ogg"
          : "webm";

      const formData = new FormData();

      formData.append(
        "file",
        audioBlob,
        `recording.${extension}`
      );

      setTranscribing(true);
      const sttStarted = performance.now();

      try {
        const response = await fetchWithSession(
          `${API_URL}/api/voice/transcribe`,
          {
            method: "POST",
            body: formData,
          }
        );

        const data = await response.json();

        if (!response.ok) {
          throw new Error(
            data.detail || "Unable to transcribe audio."
          );
        }

        console.debug("doit.voice.stt_ms", Math.round(performance.now() - sttStarted));
        const cleanedTranscript = typeof data.transcript === "string" ? data.transcript.trim() : "";
        if (!cleanedTranscript) {
          setVoiceError("I didn't catch anything clearly. Please try again.");
          emitCompanionEvent({ type: "IDLE" });
          return;
        }
        setTranscript(cleanedTranscript);
        void sendMessage(cleanedTranscript, data.language_code || undefined);
      } catch (err) {
        setVoiceError(
          err instanceof Error
            ? err.message
            : "Voice transcription failed."
        );
        emitCompanionEvent({ type: "ERROR" });
      } finally {
        setTranscribing(false);
      }
    };

    recorder.start();
    setRecording(true);
    emitCompanionEvent({ type: "LISTENING" });
    try {
      microphoneMeterRef.current = monitorMicrophone(stream, (level) => {
        emitCompanionEvent({ type: "AUDIO_LEVEL", level });
      });
      microphoneMeterRef.current.start();
    } catch {
      microphoneMeterRef.current = null;
    }

    // Saaras synchronous transcription supports recordings up to 30 seconds.
    recordingTimeoutRef.current = setTimeout(() => {
      stopRecording();
    }, 30_000);
  } catch (err) {
    microphoneMeterRef.current?.dispose();
    microphoneMeterRef.current = null;
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;

    setRecording(false);

    setVoiceError(
      err instanceof Error
        ? err.message
        : "Unable to access the microphone."
    );
    emitCompanionEvent({ type: "ERROR" });
  } finally {
    startingRecordingRef.current = false;
  }
};

const toggleRecording = () => {
  if (voiceModeActive || voiceModePaused) {
    stopVoiceMode();
  }
  if (recording) {
    stopRecording();
  } else if (!transcribing && !loading) {
    void startRecording();
  }
};
  const submitMessage = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (voiceModeActive) {
      pauseVoiceMode();
    }
    void sendMessage(description);
  };

  const endConversation = () => {
    conversationGenerationRef.current += 1;
    requestGate.cancel();
    const id = conversationIdRef.current;
    if (id) window.sessionStorage.setItem(`doit.conversationEnded.${id}`, "true");
    voiceControllerRef.current?.stop();
    activeRequestAbortRef.current?.abort();
    if (recording) stopRecording();
    if (activeAudioRef.current && !activeAudioRef.current.paused) activeAudioRef.current.pause();
    cancelOpeningPlayback(openingSpeechKeyRef.current);
    setConversationEnded(true);
    setLoading(false);
    emitCompanionEvent({ type: "IDLE" });
  };

  const startNewConversation = async () => {
    if (clearingConversation) return;
    setClearingConversation(true);
    setError("");
    let createdId: string;
    try {
      const response = await fetchWithSession(`${API_URL}/api/conversations/`, { method: "POST" });
      const data = await response.json();
      if (!response.ok || !data.success || !data.conversation?.id) throw new Error(data.detail || "Could not clear this conversation. Please try again.");
      createdId = data.conversation.id as string;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not clear this conversation. Please try again.");
      setClearingConversation(false);
      return;
    }
    conversationGenerationRef.current += 1;
    requestGate.cancel();
    const previousId = conversationIdRef.current;
    if (previousId) window.sessionStorage.removeItem(`doit.conversationEnded.${previousId}`);
    voiceControllerRef.current?.stop();
    mediaRecorderRef.current?.stop?.();
    mediaRecorderRef.current = null;
    microphoneMeterRef.current?.dispose();
    microphoneMeterRef.current = null;
    mediaStreamRef.current?.getTracks().forEach((track) => track.stop());
    mediaStreamRef.current = null;
    if (activeAudioRef.current) { activeAudioRef.current.pause(); activeAudioRef.current.currentTime = 0; activeAudioRef.current = null; }
    activeRequestAbortRef.current?.abort();
    cancelOpeningPlayback(openingSpeechKeyRef.current);
    openingSpeechKeyRef.current = nextOpeningSpeechKey();
    setGreetingSpeechStatus("idle");
    window.sessionStorage.setItem("doit.conversationId", createdId);
    conversationInitialization = null;
    conversationIdRef.current = null;
    restoredConversationMessagesRef.current = [];
    setConversationId(createdId);
    setMessages([]);
    setError("");
    setFailedTurn(null);
    setLoading(false);
    setConversationEnded(false);
    setDescription("");
    setTranscript("");
    setTranscribing(false);
    setRecording(false);
    setVoiceError("");
    setVoiceSession(initialVoiceSessionContext);
    setFailedTurn(null);
    setShowOpeningGreeting(false);
    setClearDialogOpen(false);
    setConversationMenuOpen(false);
    setClearingConversation(false);
    emitCompanionEvent({ type: "IDLE" });
  };

  return (
    <main className="karya-app">

      {/* Header */}
      <header className="karya-header">
        <Link
          href="/app"
          className="karya-wordmark"
        >
          DoIt Buddy<span>.</span>
        </Link>

        <div className="karya-header-meta">
          <span className="karya-connection">
            <span
              className={`karya-connection-dot ${
                apiStatus === "Connected"
                  ? "is-connected"
                  : "is-offline"
              }`}
            />
            {apiStatus === "Connected" ? "Services ready" : "Services unavailable"}
          </span>
          <span className="karya-session-mark"><span /> Private session</span>
          <div className="karya-conversation-menu-wrap">
            <button type="button" className="karya-menu-trigger" aria-label="Conversation menu" aria-haspopup="menu" aria-expanded={conversationMenuOpen} onClick={() => setConversationMenuOpen((open) => !open)}>•••</button>
            {conversationMenuOpen && <div className="karya-conversation-menu" role="menu"><button type="button" role="menuitem" onClick={() => { setConversationMenuOpen(false); setClearDialogOpen(true); }}>Clear conversation</button><button type="button" role="menuitem" onClick={() => { setConversationMenuOpen(false); void logout(); }}>Log out and clear session</button></div>}
          </div>
        </div>
      </header>
      {googleNotice && <div role="status" className="karya-google-notice">{googleNotice}<button type="button" aria-label="Dismiss Google connection message" onClick={() => setGoogleNotice("")}>×</button></div>}

      {clearDialogOpen && <div className="karya-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !clearingConversation) setClearDialogOpen(false); }}><section className="karya-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="clear-conversation-title"><p className="karya-eyebrow">NEW CONVERSATION</p><h2 id="clear-conversation-title">Clear conversation?</h2><p>This will clear the messages in your current conversation and start a fresh session. Your tasks, reminders, Google data, approved journeys, and long-term memory will be kept.</p>{error && <p className="karya-dialog-error" role="alert">{error}</p>}<div className="karya-dialog-actions"><button type="button" className="karya-button karya-button--quiet" disabled={clearingConversation} onClick={() => { setClearDialogOpen(false); setError(""); }}>Keep conversation</button><button type="button" className="karya-button karya-button--clear" disabled={clearingConversation} onClick={() => void startNewConversation()}>{clearingConversation ? "Starting fresh…" : "Clear conversation"}</button></div></section></div>}

      <section className="karya-workspace">
        <div className="karya-primary">
        <div className="karya-stage" data-state={voiceSession.state.toLowerCase()} aria-labelledby="karya-stage-title">
          <div className="karya-stage-architecture" aria-hidden="true">
            <span className="karya-architecture-ring karya-architecture-ring--outer" />
            <span className="karya-architecture-ring karya-architecture-ring--inner" />
            <span className="karya-stage-horizon" />
            <span className="karya-stage-light" />
          </div>
          <div className="karya-stage-content">
            <p className="karya-eyebrow">A COMPANION FOR WHAT MATTERS</p>

        {/* Companion */}
        <div className="karya-companion-anchor">
          <Companion />
        </div>

        {/* Autonomous Voice Mode Controls */}
        <div className="karya-voice-controls" aria-label="Voice mode controls">
          {!voiceModeActive && !voiceModePaused && (
            <button
              type="button"
              disabled={conversationEnded || loading}
              onClick={() => void startVoiceMode()}
              className="karya-button karya-button--primary"
            >
              Start Voice
            </button>
          )}
          {voiceModeActive && (
            <button
              type="button"
              onClick={pauseVoiceMode}
              className="karya-button karya-button--quiet"
            >
              Pause Listening
            </button>
          )}
          {voiceModePaused && (
            <button
              type="button"
              disabled={conversationEnded}
              onClick={resumeVoiceMode}
              className="karya-button karya-button--primary"
            >
              Resume Listening
            </button>
          )}
          {(voiceModeActive || voiceModePaused) && (
            <button
              type="button"
              onClick={stopVoiceMode}
              className="karya-button karya-button--stop"
            >
              Stop Voice
            </button>
          )}
          {voiceSession.state !== "IDLE" && (
            <span
              role="status"
              aria-live="polite"
              className="karya-state-pill"
            >
              <span className={`karya-state-dot karya-state-dot--${voiceSession.state.toLowerCase()}`} />
              {voiceStateLabel(voiceSession.state)}
            </span>
          )}
        </div>
        {voiceSession.state === "ERROR" && voiceSession.error && (
          <p className="karya-stage-error" role="alert">
            {voiceSession.error}
          </p>
        )}

        <h1 id="karya-stage-title" className="karya-stage-title">What would feel like progress?</h1>

        {showOpeningGreeting && messages.length === 0 && !conversationEnded && (
          <div className="karya-opening" aria-live="polite">
            <p>
              {ENGLISH_OPENING_GREETING}
            </p>
            {greetingSpeechStatus === "blocked" && (
              <button
                type="button"
                onClick={() => {
                  void resumeOpeningPlayback(openingSpeechKeyRef.current).then(setGreetingSpeechStatus);
                }}
                className="karya-button karya-button--quiet"
              >
                Play greeting
              </button>
            )}
            {greetingSpeechStatus === "loading" && <p>Preparing voice…</p>}
            {greetingSpeechStatus === "unavailable" && <p>Voice is unavailable right now. The welcome text is here.</p>}
          </div>
        )}
          </div>
        </div>

        {messages.length > 0 && (
          <div
            aria-live="polite"
            className="karya-conversation"
          >
            {messages.map((message) => (
              <article
                key={message.id}
                className={`karya-message ${
                  message.role === "user"
                    ? "karya-message--user"
                    : "karya-message--assistant"
                }`}
              >
                <p className="karya-message-speaker">
                  {message.role === "user" ? "You" : "DoIt Buddy"}
                </p>
                <p className="karya-message-content">
                  {message.content}
                </p>
                {(message.audioBase64 || (message.audioSegments && message.audioSegments.length > 0)) && (
                  <ReactiveAudio
                    audioBase64={message.audioBase64}
                    audioSegments={message.audioSegments}
                    streamComplete={message.streamComplete ?? true}
                    autoPlay={message.id === messages[messages.length - 1]?.id}
                    finalExpression={message.orbExpression}
                    audioRef={(element) => { activeAudioRef.current = element; }}
                    onPlaybackError={(speechError) => setMessages((current) => current.map((item) => item.id === message.id ? { ...item, speechError } : item))}
                  />
                )}
                {message.speechError && (
                  <p className="mt-2 text-xs text-amber-300">
                    {message.speechError} The text reply is available above.
                  </p>
                )}
                {message.metadata?.capability && (
                  <CapabilityDraftCard
                    message={message}
                    apiUrl={API_URL}
                    conversationId={conversationId}
                    onSaved={(nextMessage) => setMessages((current) => current.map((item) => item.id === message.id ? nextMessage : item))}
                  />
                )}
                {message.metadata?.capability && (
                  <VideoTranscriptCard
                    capability={message.metadata.capability}
                    apiUrl={API_URL}
                    conversationId={conversationId}
                    onComplete={(assistant) => setMessages((current) => [...current, assistant])}
                  />
                )}
                {message.taskPlan && (
                  <TaskPlanCard
                    plan={message.taskPlan}
                    apiUrl={API_URL}
                    conversationId={conversationId}
                    onUpdated={(proposal) => {
                      setMessages((current) => current.map((item) => item.id === message.id ? { ...item, taskPlan: proposal } : item));
                    }}
                  />
                )}
                {message.contextualSuggestion && (
                  <ContextualSuggestionCard
                    suggestion={message.contextualSuggestion}
                    apiUrl={API_URL}
                    onUpdated={(status, text, proposal) => {
                      setMessages((current) => current.map((item) => item.id === message.id ? { ...item, contextualSuggestion: { ...message.contextualSuggestion!, status }, contextualActionProposal: proposal ?? null } : item));
                      setMessages((current) => [...current, { id: crypto.randomUUID(), role: "assistant", content: text, contextualActionProposal: proposal ?? null }]);
                    }}
                  />
                )}
                {message.contextualActionProposal && (
                  <ContextualActionProposalCard
                    proposal={message.contextualActionProposal}
                    apiUrl={API_URL}
                    onUpdated={(proposal) => setMessages((current) => current.map((item) => item.id === message.id ? { ...item, contextualActionProposal: proposal } : item))}
                  />
                )}
              </article>
            ))}
            {loading && (
              <p className="karya-thinking" role="status">
                {voiceSession.state === "TRANSCRIBING" ? "Transcribing…" : "Thinking…"}
              </p>
            )}
          </div>
        )}

        {messages.some((message) => message.role === "user") && !conversationEnded && (
          <button type="button" disabled={loading} onClick={endConversation} className="karya-end-session">
            End session
          </button>
        )}
        {conversationEnded && (
          <div className="karya-session-ended" role="status">
            <p>{CLOSING_MESSAGE}</p>
            <button type="button" onClick={startNewConversation} className="karya-button karya-button--quiet">
              Begin again
            </button>
          </div>
        )}

        {/* Suggestions */}
        <div className="karya-suggestions">
          {suggestions.map((suggestion) => (
            <button
              key={suggestion}
              disabled={conversationEnded || loading}
              onClick={() => void sendMessage(suggestion)}
              className="karya-suggestion"
            >
              {suggestion}
              <span>
                Continue →
              </span>
            </button>
          ))}
        </div>
        {/* Proactive recommendations */}
        <div className="karya-recommendations">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2>
                Needs your attention
              </h2>
              <p>
                Pending items from your reminders and task activity.
              </p>
            </div>

            <span className="karya-count">
              {recommendations.length} pending
            </span>
          </div>

          {recommendationLoading && recommendations.length === 0 && (
            <p className="karya-muted">
              Checking for things that need your attention...
            </p>
          )}

          {recommendationError && (
            <p className="karya-error-text">
              {recommendationError}
            </p>
          )}

          {!recommendationLoading && !recommendationError && recommendations.length === 0 && (
            <div className="karya-empty-state">
              <p>
                You’re caught up. There are no pending items that need your attention.
              </p>
            </div>
          )}

          <div className="space-y-3">
            {recommendations.map((recommendation) => (
              <div
                key={recommendation.id}
                className="karya-recommendation-card"
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <h3>
                      {recommendation.title}
                    </h3>

                    <p>
                      {recommendation.message}
                    </p>
                  </div>

                  <span className="karya-urgency">
                    {recommendation.urgency}
                  </span>
                </div>

                {recommendation.suggested_action && (
                  <p className="karya-muted">
                    Suggested action: {recommendation.suggested_action}
                  </p>
                )}

                <div className="mt-4 flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={recommendationActionId === recommendation.id}
                    onClick={() =>
                      void handleRecommendationAction(
                        recommendation.id,
                        "approve"
                      )
                    }
                    className="karya-button karya-button--quiet"
                  >
                    Approve
                  </button>

                  <button
                    type="button"
                    disabled={recommendationActionId === recommendation.id}
                    onClick={() =>
                      void handleRecommendationAction(
                        recommendation.id,
                        "defer",
                        new Date(Date.now() + 60 * 60 * 1000).toISOString()
                      )
                    }
                    className="karya-button karya-button--quiet"
                  >
                    Remind me in 1 hour
                  </button>

                  <button
                    type="button"
                    disabled={recommendationActionId === recommendation.id}
                    onClick={() =>
                      void handleRecommendationAction(
                        recommendation.id,
                        "dismiss"
                      )
                    }
                    className="karya-button karya-button--quiet"
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {error && (
          <div role="alert" className="karya-request-error">
            <p>{error}</p>
            {failedTurn && !conversationEnded && (
              <button
                type="button"
                disabled={loading}
                onClick={() => void sendMessage(failedTurn.content, failedTurn.languageCode, {
                  requestId: failedTurn.requestId,
                  optimisticUserId: failedTurn.optimisticUserId,
                })}
                className="karya-button karya-button--quiet"
              >
                {loading ? "Retrying…" : "Retry"}
              </button>
            )}
          </div>
        )}
        </div>

        <aside className="karya-context-panel" aria-label="Tasks and connected context">
          <div className="karya-panel-heading">
            <p className="karya-eyebrow">YOUR MOMENTUM</p>
            <h2>Keep the thread.</h2>
            <p>Plans and context, ready when you need them.</p>
          </div>
          <ChooseTask apiUrl={API_URL} onGuide={(text) => void sendMessage(text)} />
          <VerifiedMilestones apiUrl={API_URL} />
          <EmailInbox apiUrl={API_URL} onAnalyze={analyzeEmailInCompanion} demoMode={demoMode} />
        </aside>
        
            </section>
       

      {voiceError && <p className="karya-voice-feedback" role="alert">{voiceError}</p>}

      {/* Bottom input */}
      <div className="karya-dock">
        {demoMode ? <section className="karya-email-context" aria-label="Synthetic document preview"><p className="karya-eyebrow">DEMO DOCUMENT</p><h2 className="mt-1 text-sm font-medium text-zinc-100">Workshop brief</h2><p className="mt-2 text-xs text-zinc-500">Synthetic sample · includes a Friday review date and three preparation steps. No document is uploaded or processed in Demo Mode.</p></section> : <DocumentUpload apiUrl={API_URL} sessionId={conversationId} onDiscuss={(text) => void sendMessage(text)} />}
        <form
          onSubmit={submitMessage}
          className="karya-dock-form"
        >
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Speak or type what’s on your mind…"
            maxLength={4000}
            disabled={loading || conversationEnded}
            aria-label="Message DoIt Buddy"
            className="karya-dock-input"
          />
          {/* Voice input */}
          <button
            type="button"
            onClick={toggleRecording}
            disabled={transcribing || loading || conversationEnded}
            title={
              recording
                ? "Stop recording"
                : transcribing
                  ? "Transcribing audio"
                  : "Start voice recording"
            }
            aria-label={
              recording ? "Stop recording" : "Start voice recording"
            }
            className={`karya-dock-mic ${recording ? "is-recording" : ""}`}
          >
            {recording ? <span aria-hidden="true">■</span> : (
              <svg aria-hidden="true" viewBox="0 0 24 24" width="19" height="19" fill="none">
                <rect x="9" y="3" width="6" height="11" rx="3" stroke="currentColor" strokeWidth="1.6" />
                <path d="M6.5 11.5a5.5 5.5 0 0 0 11 0M12 17v4m-3 0h6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            )}
          </button>
          <button
            type="submit"
            disabled={loading || conversationEnded || !description.trim()}
            className="karya-send-button"
          >
            {loading ? "…" : "Send"}
          </button>
        </form>

        <p className="karya-dock-note">
          You stay in control. DoIt Buddy asks before consequential actions.
        </p>
      </div>

      <footer id="about" className="sr-only">
        DoIt Buddy — A voice-first companion for turning intention into verified action.
      </footer>
    </main>
  );
}

export default function Home() {
  return <CompanionApp />;
}

function DocumentUpload({ apiUrl, sessionId, onDiscuss }: { apiUrl: string; sessionId: string | null; onDiscuss: (text: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [pages, setPages] = useState(1);
  const [busy, setBusy] = useState(false);
  const [estimate, setEstimate] = useState<string | null>(null);
  const [status, setStatus] = useState("");
  const [content, setContent] = useState("");
  const start = async () => {
    if (!file || !sessionId) return;
    setBusy(true); setStatus("");
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      const b64 = btoa(Array.from(bytes, (byte) => String.fromCharCode(byte)).join(""));
      const preflight = await fetchWithSession(`${apiUrl}/api/documents/reserve`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId, content_base64: b64, page_count: pages, operation: "parse", confirmed: false }) });
      const data = await preflight.json();
      if (!preflight.ok && !String(data.detail).includes("confirmation")) throw new Error(data.detail || "Could not estimate processing cost.");
      const cost = data.estimated_cost ?? "configured rate unavailable";
      setEstimate(cost);
      if (!window.confirm(`Estimated Parse cost: ${cost} configured billing units. Process this document?`)) { setStatus("Processing cancelled."); return; }
      const form = new FormData(); form.set("session_id", sessionId); form.set("page_count", String(pages)); form.set("confirmed", "true"); form.set("file", file); form.set("language", "en-IN");
      const response = await fetchWithSession(`${apiUrl}/api/documents/parse`, { method: "POST", body: form });
      const job = await response.json();
      if (!response.ok) throw new Error(job.detail || "Could not submit document.");
      setStatus(`Document status: ${job.status}${job.job_id ? ` · job ${job.job_id}` : ""}`);
      if (!job.id) return;
      for (let i = 0; i < 90; i++) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const poll = await fetchWithSession(`${apiUrl}/api/documents/${job.id}`); const result = await poll.json();
        setStatus(`Document status: ${result.status}`);
        if (["completed", "partially_completed"].includes(result.status)) { setContent(result.content || ""); return; }
        if (["failed", "rejected", "uncertain"].includes(result.status)) { setStatus(`Document status: ${result.status}${result.detail ? ` · ${result.detail}` : ""}`); return; }
      }
      setStatus("Still processing. You can keep this conversation open and check again later.");
    } catch (error) { setStatus(error instanceof Error ? error.message : "Document processing failed."); }
    finally { setBusy(false); }
  };
  return <section className="mx-3 mb-2 rounded-xl border border-white/10 bg-black/20 p-3" aria-label="Document upload">
    <div className="flex flex-wrap items-center gap-2"><input type="file" accept="application/pdf,.pdf" onChange={(event) => { setFile(event.target.files?.[0] ?? null); setEstimate(null); }} aria-label="Choose PDF document" className="max-w-56 text-xs text-zinc-300" /><input type="number" min={1} max={20} value={pages} onChange={(event) => setPages(Number(event.target.value))} aria-label="Document pages" className="w-16 rounded border border-white/10 bg-black/30 px-2 py-1 text-xs" /><button type="button" disabled={!file || !sessionId || busy} onClick={() => void start()} className="karya-button karya-button--quiet">{busy ? "Processing…" : "Upload document"}</button>{estimate && <span className="text-xs text-zinc-400">Estimate: {estimate}</span>}</div>
    {status && <p role="status" className="mt-2 text-xs text-zinc-300">{status}</p>}{content && <><pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-black/20 p-2 text-xs text-zinc-300">{content.slice(0, 6000)}</pre><button type="button" onClick={() => onDiscuss(`Discuss this parsed document: ${content.slice(0, 12000)}`)} className="karya-button karya-button--quiet mt-2">Discuss document</button></>}
  </section>;
}

