import { useEffect, useState } from "react";
import { api, type AutomationSchedule, type QuarantineItem, type QuarantineSettings, type SystemStatus } from "./api";
import { FolderLinks } from "./FolderLinks";

type Destination = "library" | "browser" | "duplicates" | "review" | "consolidate" | "ai" | "settings";
type Theme = "dark" | "light";

function useSystemStatus(): { status: SystemStatus | null; error: string | null } {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.status().then(setStatus).catch((cause) => setError(String(cause))); }, []);
  return { status, error };
}

function PageHead({ eyebrow, title, description }: { eyebrow: string; title: string; description: string }) {
  return <div className="ex-page-head"><p className="ex-kicker">{eyebrow}</p><h1 className="ex-page-title">{title}</h1><p className="ex-page-copy">{description}</p></div>;
}

function StatusItem({ label, value, tone }: { label: string; value: string; tone?: "success" | "warning" }) {
  return <div className="flex flex-wrap items-center justify-between gap-3 border-b border-neutral-700 py-3 last:border-0"><dt className="text-sm text-neutral-400">{label}</dt><dd className={tone ? `ex-badge ex-badge--${tone}` : "text-sm font-medium"}>{value}</dd></div>;
}

export function SettingsPage({ theme, onThemeChange, onNavigate, authed, isAdmin }: { theme: Theme; onThemeChange: (theme: Theme) => void; onNavigate: (tab: Destination) => void; authed: boolean; isAdmin: boolean }) {
  const { status, error } = useSystemStatus();
  const [schedule, setSchedule] = useState<AutomationSchedule | null>(null);
  const [hours, setHours] = useState(0);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [quarantineSettings, setQuarantineSettings] = useState<QuarantineSettings | null>(null);
  const [quarantined, setQuarantined] = useState<QuarantineItem[]>([]);
  const [quarantineError, setQuarantineError] = useState<string | null>(null);
  const [savingQuarantine, setSavingQuarantine] = useState(false);
  useEffect(() => { api.automation().then((value) => { setSchedule(value); setHours(value.scan_interval_hours); }).catch((cause) => setScheduleError(String(cause))); }, []);
  useEffect(() => { if (!authed) return; void Promise.all([api.quarantineSettings(), api.quarantine()]).then(([settings, files]) => { setQuarantineSettings(settings); setQuarantined(files.items); }).catch((cause) => setQuarantineError(String(cause))); }, [authed]);
  const saveSchedule = async () => { setSaving(true); setScheduleError(null); try { setSchedule(await api.updateAutomation(hours)); } catch (cause) { setScheduleError(String(cause)); } finally { setSaving(false); } };
  const updateQuarantine = async (value: QuarantineSettings) => { setSavingQuarantine(true); setQuarantineError(null); try { setQuarantineSettings(await api.updateQuarantineSettings(value)); } catch (cause) { setQuarantineError(String(cause)); } finally { setSavingQuarantine(false); } };
  const restore = async (file: QuarantineItem) => { setSavingQuarantine(true); setQuarantineError(null); try { await api.restoreTrack(file.key); setQuarantined((items) => items.filter((item) => item.key !== file.key)); } catch (cause) { setQuarantineError(String(cause)); } finally { setSavingQuarantine(false); } };
  const retryQuarantine = async (file: QuarantineItem) => { setSavingQuarantine(true); setQuarantineError(null); try { await api.retryQuarantine(file.key); setQuarantined((items) => items.map((item) => item.key === file.key ? { ...item, status: "quarantined" } : item)); } catch (cause) { setQuarantineError(String(cause)); } finally { setSavingQuarantine(false); } };
  return <div className="space-y-5"><PageHead eyebrow="Workspace" title="Settings" description="Choose appearance and optional library scan schedule. Review current server status." />
    <section className="ex-card"><h2 className="text-lg font-semibold">Appearance</h2><p className="mt-1 text-sm text-neutral-400">Saved in this browser.</p><div className="mt-5"><p className="mb-2 text-sm font-medium">Theme</p><div className="inline-flex" role="group" aria-label="Theme"><button className="ex-choice" aria-pressed={theme === "dark"} onClick={() => onThemeChange("dark")}>Dark</button><button className="ex-choice" aria-pressed={theme === "light"} onClick={() => onThemeChange("light")}>Light</button></div></div></section>
    <section className="ex-card"><div className="flex flex-wrap items-start justify-between gap-4"><div><h2 className="text-lg font-semibold">Current system</h2><p className="mt-1 text-sm text-neutral-400">Active server configuration.</p></div><button className="ex-button ex-button--secondary ex-button--sm" onClick={() => onNavigate("ai")}>AI providers</button></div>
      {error && <p role="alert" className="mt-5 text-sm text-red-400">Could not load system status: {error}</p>}
      {!status && !error && <p role="status" className="mt-5 text-sm text-neutral-400">Loading status…</p>}
      {status && <dl className="mt-4"><StatusItem label="Application version" value={status.version} /><StatusItem label="AI mode" value={status.ai_mode.replaceAll("_", " ")} /><StatusItem label="Cloud AI" value={status.ai_cloud_enabled ? "Enabled" : "Disabled"} tone={status.ai_cloud_enabled ? "warning" : undefined} /><StatusItem label="Metadata writing" value={status.metadata_write_enabled ? "Enabled" : "Disabled"} tone={status.metadata_write_enabled ? "warning" : undefined} /><StatusItem label="Music library" value={status.music_library_configured ? "Configured" : "Not configured"} tone={status.music_library_configured ? "success" : "warning"} /></dl>}
      <p className="mt-4 text-xs text-neutral-500">Server options are managed through deployment configuration.</p>
    </section>
    <FolderLinks authed={authed} isAdmin={isAdmin} onOpenBrowser={() => onNavigate("browser")} />
    <section className="ex-card"><h2 className="text-lg font-semibold">Library scan schedule</h2><p className="mt-1 text-sm text-neutral-400">Optional scans refresh the index. They do not analyse tracks or write metadata.</p><div className="mt-4 flex flex-wrap items-end gap-3"><label className="text-sm">Interval<select className="ex-field ml-2 px-3 py-2" value={hours} onChange={(e) => setHours(Number(e.target.value))}><option value={0}>Off</option><option value={6}>Every 6 hours</option><option value={24}>Daily</option><option value={168}>Weekly</option></select></label><button className="ex-button ex-button--sm" disabled={!authed || saving || !schedule || hours === schedule.scan_interval_hours} onClick={saveSchedule}>{saving ? "Saving…" : "Save schedule"}</button></div>{schedule?.next_scan_at && <p className="mt-3 text-xs text-neutral-400">Next scan: {new Date(schedule.next_scan_at).toLocaleString()}</p>}{scheduleError && <p role="alert" className="mt-3 text-xs text-red-400">{scheduleError}</p>}</section>
    <section className="ex-card space-y-4"><div><h2 className="text-lg font-semibold">Song removal</h2><p className="mt-1 text-sm text-neutral-400">Admin only. Removed files move to a recoverable quarantine outside the music folder.</p></div>
      {quarantineSettings && <div className="space-y-3"><label className="flex items-center gap-3 text-sm"><input type="checkbox" checked={quarantineSettings.song_deletion_enabled} disabled={savingQuarantine} onChange={(event) => void updateQuarantine({ ...quarantineSettings, song_deletion_enabled: event.target.checked })} />Allow song removal from the linked folder</label><label className="flex items-center gap-3 text-sm"><input type="checkbox" checked={quarantineSettings.ai_duplicate_suggestions_enabled} disabled={savingQuarantine} onChange={(event) => void updateQuarantine({ ...quarantineSettings, ai_duplicate_suggestions_enabled: event.target.checked })} />Allow AI duplicate suggestions; admin approves each exact file</label></div>}
      {quarantined.length > 0 && <div><h3 className="text-sm font-semibold">Recover files</h3><div className="mt-2 space-y-2">{quarantined.map((file) => <div key={file.key} className="flex flex-wrap items-center justify-between gap-2 text-sm"><span className="break-all">{file.relative_path}</span>{file.status === "pending" ? <button className="ex-button ex-button--sm ex-button--secondary" disabled={savingQuarantine} onClick={() => void retryQuarantine(file)}>Finish interrupted move</button> : <button className="ex-button ex-button--sm ex-button--secondary" disabled={savingQuarantine} onClick={() => void restore(file)}>Restore</button>}</div>)}</div></div>}
      {quarantineError && <p role="alert" className="text-xs text-red-400">{quarantineError}</p>}</section>
  </div>;
}

const steps = [
  { title: "Connect music folders", text: "Set MUSIC_LIBRARY_PATH to a folder on the host. For other local drives, first create an empty mount target inside the main music folder, then bind mount each drive there in both API and writer containers. After restarting, use Settings → Linked music folders to select it, then start a library scan. Linking saves a Browser shortcut; it does not create a Docker mount or move files.", tab: "settings" as Destination, action: "Open Settings" },
  { title: "Scan the library", text: "Scan indexes supported audio files and reads existing tags. A scan alone does not create review proposals.", tab: "library" as Destination, action: "Open library" },
  { title: "Find and listen", text: "Search titles, filenames, paths and metadata in any script. Browser follows real folders and previews JPEG, PNG, GIF and WebP images. Player shows available cover art and opens MP3 metadata editing directly.", tab: "browser" as Destination, action: "Open Browser" },
  { title: "Analyse tracks", text: "Start AI review for one track or the full library. Filenames, folders and tags help find candidates; MusicBrainz provides proposed metadata.", tab: "library" as Destination, action: "Start review" },
  { title: "Review and correct", text: "Proposals appear as analysis runs. Edit title, artist or album when needed, then approve or reject. The queue refreshes while open.", tab: "review" as Destination, action: "Open queue" },
  { title: "Apply metadata", text: "Only approved proposals can be applied. MP3 writes require server enablement, check the original file and keep a rollback option.", tab: "review" as Destination, action: "Review changes" },
  { title: "Merge similar names", text: "Variant spellings of the same artist or album are grouped automatically. Pick the canonical name; merging creates review proposals like any other change. Covers can be fetched from the Cover Art Archive or uploaded per track.", tab: "consolidate" as Destination, action: "Merge names" },
  { title: "Review duplicates", text: "The Duplicates tab separates matching recordings from byte-identical files. Collapse Same recording to reach exact files quickly. Admins can enable recoverable file removal in Settings; each exact copy needs separate approval and one copy stays.", tab: "duplicates" as Destination, action: "Open duplicates" },
  { title: "Choose an AI model", text: "The AI page detects local models from configured providers when opened; Refresh also checks configured cloud providers. Select an available model. The recommended default is the current selection or first offered model, not a quality ranking.", tab: "ai" as Destination, action: "Open AI providers" },
];

export function DocsPage({ onNavigate }: { onNavigate: (tab: Destination) => void }) {
  return <div className="space-y-5"><PageHead eyebrow="Guide" title="How it works" description="Browse, identify, review and manage your music library." />
    <section className="ex-card">{steps.map((step, index) => <div className="ex-doc-step" key={step.title}><span className="ex-doc-step__index">{String(index + 1).padStart(2, "0")}</span><div><h2 className="text-lg font-semibold">{step.title}</h2><p className="mt-1 max-w-2xl text-sm leading-6 text-neutral-400">{step.text}</p><button className="ex-button ex-button--ghost ex-button--sm mt-3" onClick={() => onNavigate(step.tab)}>{step.action} →</button></div></div>)}</section>
    <section className="ex-card space-y-3"><h2 className="text-lg font-semibold">Connect local music</h2><ol className="list-decimal space-y-2 pl-5 text-sm leading-6 text-neutral-400"><li>Set MUSIC_LIBRARY_PATH in the private deployment environment to an existing host music folder. The API sees it at /music with read-only access.</li><li>For another drive, create an empty target folder inside the main host music folder, then bind mount the drive to that path in both api and writer, such as /music/Drive2. Keep the API mount read-only. Set the writer mount writable only if file editing is intended.</li><li>Restart the stack and confirm the folder appears under Settings → Linked music folders. Browse into it and select Link this folder.</li><li>Start a scan from Music Library. The scan indexes songs in all mounted folders; a saved link adds a Browser shortcut and can be unlinked without deleting files.</li></ol><p className="text-xs text-neutral-400">The README contains a Compose override example. Docker or TrueNAS must be configured by the host administrator; Settings cannot mount an unshared drive.</p></section>
    <section className="ex-card ex-card--quiet"><h2 className="text-lg font-semibold">Good to know</h2><ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-6 text-neutral-400"><li>The browser cannot access arbitrary host drives. Add a Docker bind mount first; the API mount stays read-only. See the README for a Compose override example.</li><li>AI interpretation helps search; it does not write music files.</li><li>Editing an approved proposal returns it to review, so you approve the correction before applying it.</li><li>Cloud AI requires separate server authorization. Local or no AI modes remain available.</li><li>Applied metadata can be rolled back from the review queue when writing is enabled.</li><li>Admins can rename a real audio file in its current folder. The extension stays the same and pending metadata proposals are cleared.</li><li>Removed songs move to recoverable quarantine outside the music folder; restore them in Settings.</li><li>The sidebar dot shows API, database, music folder and writer status. Hover for details.</li></ul></section>
  </div>;
}

export function AboutPage({ onNavigate }: { onNavigate: (tab: Destination) => void }) {
  const { status, error } = useSystemStatus();
  return <div className="space-y-5"><PageHead eyebrow="About" title="Music Intelligence" description="Self-hosted music library analysis and metadata review." />
    <section className="ex-card"><h2 className="text-lg font-semibold">Built for careful changes</h2><p className="mt-3 max-w-2xl text-sm leading-6 text-neutral-400">The app scans existing music, searches for candidate metadata, and keeps proposed changes in a review queue. Metadata writes require approval and pass through a guarded writer. Admin-enabled song removal moves files to recoverable quarantine.</p><div className="mt-6 flex flex-wrap gap-2"><button className="ex-button" onClick={() => onNavigate("library")}>Open library</button><button className="ex-button ex-button--secondary" onClick={() => onNavigate("settings")}>View settings</button></div></section>
    <section className="ex-card ex-card--quiet"><h2 className="text-lg font-semibold">Application</h2>{status ? <dl className="mt-3"><StatusItem label="Version" value={status.version} /><StatusItem label="Service" value={status.status} tone={status.status === "ok" ? "success" : "warning"} /><StatusItem label="Interface" value="ExpoXR workspace elements" /></dl> : <p className="mt-3 text-sm text-neutral-400" role={error ? "alert" : "status"}>{error ? `Status unavailable: ${error}` : "Loading…"}</p>}</section>
  </div>;
}
