import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  api,
  getToken,
  setToken,
  type Analysis,
  type AudioDuplicateGroup,
  type ExactDuplicateGroup,
  type AudioRun,
  type BrowserPage,
  type AiSuggestions,
  type ApplyRun,
  type ArtworkStatus,
  type CoverCandidate,
  type BatchRun,
  type ConsolidationResult,
  type Discovered,
  type NameGroup,
  type Proposal,
  type Provider,
  type QuarantineSettings,
  type ReviewScope,
  type Scan,
  type ScanEligibility,
  type Statistics,
  type SystemStatus,
  type Track,
} from "./api";
import { AboutPage, DocsPage, SettingsPage } from "./InfoPages";
import frontendPackage from "../package.json";

type Tab = "overview" | "library" | "browser" | "duplicates" | "review" | "consolidate" | "ai" | "settings" | "docs" | "about";
const navigation: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "library", label: "Music library" },
  { id: "browser", label: "Browser" },
  { id: "duplicates", label: "Duplicates" },
  { id: "review", label: "Review queue" },
  { id: "consolidate", label: "Merge names" },
  { id: "ai", label: "AI providers" },
  { id: "settings", label: "Settings" },
  { id: "docs", label: "Documentation" },
  { id: "about", label: "About" },
];

function CoverArt({ track, authed }: { track: Track; authed: boolean }) {
  const [status, setStatus] = useState<ArtworkStatus | null>(null);
  const [covers, setCovers] = useState<CoverCandidate[] | null>(null);
  const [bust, setBust] = useState(0);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { setCovers(null); setBust(0); setErr(null); if (authed) api.artwork(track.id).then(setStatus).catch((e) => setErr(String(e))); else setStatus(null); }, [track.id, authed]);
  const show = status?.has_artwork;
  useEffect(() => {
    if (!authed || !show) { setImageUrl(null); return; }
    let active = true;
    let objectUrl: string | null = null;
    api.artworkImage(track.id).then((blob) => {
      if (!active) return;
      objectUrl = URL.createObjectURL(blob);
      setImageUrl(objectUrl);
    }).catch((e) => { if (active) setErr(String(e)); });
    return () => { active = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [track.id, authed, show, bust]);
  const findCovers = async () => { setBusy(true); setErr(null); try { setCovers((await api.coverCandidates(track.id)).candidates); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  const fetchCover = async (url: string) => { setBusy(true); setErr(null); try { setStatus(await api.fetchCover(track.id, url)); setBust((b) => b + 1); setCovers(null); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  const upload = async (file: File | undefined) => { if (!file) return; setBusy(true); setErr(null); try { setStatus(await api.uploadCover(track.id, file)); setBust((b) => b + 1); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  const remove = async () => { setBusy(true); setErr(null); try { await api.removeCover(track.id); setStatus(await api.artwork(track.id)); setBust((b) => b + 1); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  const rollback = async () => { setBusy(true); setErr(null); try { setStatus(await api.rollbackCover(track.id)); setBust((b) => b + 1); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  return <section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5">
    <div className="flex items-start justify-between gap-4"><h3 className="font-medium">Cover art</h3>{status?.source && show && <span className="text-xs text-neutral-500">source: {status.source}</span>}</div>
    <div className="mt-4 flex flex-wrap items-start gap-4">
      {show && imageUrl ? <img src={imageUrl} alt={`Cover of ${track.title ?? track.filename}`} className="h-40 w-40 rounded-lg border border-neutral-800 object-cover" /> : <div className="flex h-40 w-40 items-center justify-center rounded-lg border border-dashed border-neutral-700 text-xs text-neutral-500">{authed ? "No cover" : "Log in to view cover"}</div>}
      <div className="flex flex-col gap-2 text-xs">
        <button className="rounded-lg border border-indigo-500/50 px-3 py-2 text-indigo-200 hover:bg-indigo-500/10 disabled:opacity-50" disabled={!authed || busy} onClick={findCovers}>{busy && !covers ? "Searching…" : "Fetch cover online"}</button>
        <label className="rounded-lg border border-neutral-700 px-3 py-2 text-center hover:bg-neutral-800 disabled:opacity-50">{busy ? "Working…" : "Upload cover"}<input type="file" accept="image/jpeg,image/png,image/gif" className="sr-only" disabled={!authed || busy} onChange={(e) => upload(e.target.files?.[0])} /></label>
        {show && <button className="rounded-lg border border-red-500/50 px-3 py-2 text-red-200 hover:bg-red-500/10 disabled:opacity-50" disabled={!authed || busy} onClick={remove}>Remove cover</button>}
        {status?.can_rollback && <button className="rounded-lg border border-neutral-700 px-3 py-2 text-neutral-200 hover:bg-neutral-800 disabled:opacity-50" disabled={!authed || busy} onClick={rollback}>Restore previous cover</button>}
        <p className="max-w-56 text-neutral-500">Uploads and fetched covers are cached for display and embedded in the MP3 when metadata writes are enabled.</p>
      </div>
    </div>
    {err && <p role="alert" className="mt-3 text-sm text-red-400">{err}</p>}
    {covers && <div className="mt-4 border-t border-neutral-800 pt-3">
      {covers.length === 0 ? <p className="text-sm text-neutral-500">No Cover Art Archive releases found for this track.</p> :
        <div className="grid grid-cols-3 gap-3 sm:grid-cols-5">{covers.map((c) => <button key={c.release_group_id} disabled={!authed || busy} onClick={() => fetchCover(c.front_url)} className="group text-left" title={`${c.artist ?? "Unknown"} — ${c.title ?? "Unknown"}`}>
          <img src={c.thumb_url ?? c.front_url} alt="" loading="lazy" className="aspect-square w-full rounded-lg border border-neutral-800 object-cover group-hover:border-indigo-400" />
          <span className="mt-1 block truncate text-xs text-neutral-400">{c.title ?? "Unknown"}</span>
        </button>)}</div>}
    </div>}
  </section>;
}

function WorkspaceStatus() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const refresh = () => { void api.status().then((value) => { if (active) { setStatus(value); setFailed(false); } }).catch(() => { if (active) { setStatus(null); setFailed(true); } }); };
    refresh();
    const timer = window.setInterval(refresh, 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  const tone = failed ? "error" : status?.status ?? "warning";
  const details = failed ? "API unavailable" : status ? status.checks.map((check) => `${check.name}: ${check.detail}`).join("\n") : "Checking services";
  return <div className="ex-workspace-status" role="status" aria-label={`Workspace ${tone}. ${details.replaceAll("\n", ". ")}`} title={details}>
    <span className={`ex-workspace-status__dot ex-workspace-status__dot--${tone}`} aria-hidden="true" />
    <span>UI v{frontendPackage.version} · API {status ? `v${status.version}` : "—"}</span>
  </div>;
}

export default function App() {
  const [tab, setTab] = useState<Tab>("overview");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [authed, setAuthed] = useState(!!getToken());
  const [isAdmin, setIsAdmin] = useState(false);
  const [selectedTrack, setSelectedTrack] = useState<number | null>(null);
  const [detailOpenNonce, setDetailOpenNonce] = useState(0);
  const [playingTrack, setPlayingTrack] = useState<Track | null>(null);
  const [editTrackOnOpen, setEditTrackOnOpen] = useState(false);
  const [renameTrackOnOpen, setRenameTrackOnOpen] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">(document.documentElement.dataset.theme === "light" ? "light" : "dark");
  const navigate = (next: Tab) => { setSelectedTrack(null); setEditTrackOnOpen(false); setRenameTrackOnOpen(false); setTab(next); setMobileNavOpen(false); };
  const openTrack = (id: number) => { setEditTrackOnOpen(false); setRenameTrackOnOpen(false); setSelectedTrack(id); setDetailOpenNonce((value) => value + 1); };
  const editTrack = (id: number) => { setEditTrackOnOpen(true); setRenameTrackOnOpen(false); setSelectedTrack(id); setDetailOpenNonce((value) => value + 1); };
  const renameTrack = (id: number) => { setEditTrackOnOpen(false); setRenameTrackOnOpen(true); setSelectedTrack(id); setDetailOpenNonce((value) => value + 1); };
  useEffect(() => { if (!authed) setPlayingTrack(null); }, [authed]);
  useEffect(() => { if (!authed) { setIsAdmin(false); return; } void api.me().then((user) => setIsAdmin(user.role === "admin")).catch(() => setIsAdmin(false)); }, [authed]);
  const changeTheme = (next: "dark" | "light") => {
    setTheme(next);
    document.documentElement.dataset.theme = next;
    document.documentElement.dataset.expoTheme = next;
    try { localStorage.setItem("mi_theme", next); } catch { /* browser storage may be unavailable */ }
  };

  return (
    <div className="ex-app-shell">
      <button className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:m-3 focus:bg-neutral-900 focus:p-3" onClick={() => document.getElementById("main-content")?.focus()}>Skip to content</button>
      <aside className="ex-sidebar">
        <div className="ex-sidebar-brand"><div><div className="ex-wordmark" aria-label="ExpoXR"><span>Expo</span><span className="ex-wordmark__xr">XR</span></div><span className="ex-wordmark__descriptor">Music Intelligence</span></div><button className="ex-menu-toggle" aria-expanded={mobileNavOpen} aria-controls="main-navigation" onClick={() => setMobileNavOpen(!mobileNavOpen)}>{mobileNavOpen ? "Close" : "Menu"}</button></div>
        <nav id="main-navigation" className="ex-nav" data-open={mobileNavOpen} aria-label="Main navigation">
          <span className="ex-nav__group">Workspace</span>
          {navigation.slice(0, 8).map((item, index) => <NavButton key={item.id} item={item} index={index + 1} active={tab === item.id} onClick={() => navigate(item.id)} />)}
          <span className="ex-nav__group">Help</span>
          {navigation.slice(8).map((item, index) => <NavButton key={item.id} item={item} index={index + 9} active={tab === item.id} onClick={() => navigate(item.id)} />)}
        </nav>
        <div className="ex-sidebar-foot"><p>Self-hosted music workspace</p><WorkspaceStatus /></div>
      </aside>
      <div className="ex-app-main">
        <header className="ex-topbar"><div><p className="ex-kicker">Music Intelligence</p><p className="mt-1 text-sm font-semibold">{selectedTrack !== null ? "Track details" : navigation.find((item) => item.id === tab)?.label}</p></div><Auth authed={authed} onChange={setAuthed} /></header>
        <main id="main-content" tabIndex={-1} className="ex-main" style={playingTrack ? { paddingBottom: 144 } : undefined}>
          {selectedTrack !== null ? <TrackDetails key={`${selectedTrack}-${detailOpenNonce}`} trackId={selectedTrack} authed={authed} isAdmin={isAdmin} startEditing={editTrackOnOpen} startRenaming={renameTrackOnOpen} onBack={() => { setSelectedTrack(null); setEditTrackOnOpen(false); setRenameTrackOnOpen(false); }} onReview={() => navigate("review")} onPlay={setPlayingTrack} onRenamed={(updated) => setPlayingTrack((current) => current?.id === updated.id ? updated : current)} /> : <>
            {tab === "overview" && <Overview onLibrary={() => navigate("library")} onReview={() => navigate("review")} />}
            {tab === "library" && <Library authed={authed} isAdmin={isAdmin} onOpen={openTrack} onRename={renameTrack} onPlay={setPlayingTrack} />}
            {tab === "browser" && <Browser authed={authed} isAdmin={isAdmin} onOpen={openTrack} onEdit={editTrack} onRename={renameTrack} onPlay={setPlayingTrack} />}
            {tab === "duplicates" && <Duplicates authed={authed} onOpen={openTrack} />}
            {tab === "review" && <ReviewQueue authed={authed} onOpen={openTrack} />}
            {tab === "consolidate" && <Consolidate authed={authed} onReview={() => navigate("review")} />}
            {tab === "ai" && <AIProviders authed={authed} />}
            {tab === "settings" && <SettingsPage theme={theme} onThemeChange={changeTheme} onNavigate={navigate} authed={authed} isAdmin={isAdmin} />}
            {tab === "docs" && <DocsPage onNavigate={navigate} />}
            {tab === "about" && <AboutPage onNavigate={navigate} />}
          </>}
        </main>
        {playingTrack && <Playback track={playingTrack} isAdmin={isAdmin} onEdit={() => editTrack(playingTrack.id)} onRename={() => renameTrack(playingTrack.id)} onClose={() => setPlayingTrack(null)} />}
      </div>
    </div>
  );
}

function Playback({ track, isAdmin, onEdit, onRename, onClose }: { track: Track; isAdmin: boolean; onEdit: () => void; onRename: () => void; onClose: () => void }) {
  const [url, setUrl] = useState<string | null>(null);
  const [coverUrl, setCoverUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setUrl(null); setErr(null);
    api.audioBlob(track.id, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setUrl(objectUrl);
    }).catch((error) => { if (!controller.signal.aborted) setErr(String(error)); });
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [track.id]);
  useEffect(() => { if (url) void audio.current?.play().catch(() => undefined); }, [url]);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | null = null;
    setCoverUrl(null);
    api.artworkImage(track.id, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setCoverUrl(objectUrl);
    }).catch(() => {});
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [track.id]);
  return <section className="fixed inset-x-0 bottom-0 z-40 border-t border-neutral-700 bg-neutral-950 p-3 shadow-xl min-[901px]:left-[244px]" aria-label="Music player">
    <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-3">
      {coverUrl && <img src={coverUrl} alt={`Cover of ${track.title ?? track.filename}`} className="h-12 w-12 shrink-0 rounded object-cover" />}
      <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium">{track.title ?? track.filename}</p><p className="truncate text-xs text-neutral-400">{track.artist ?? "Unknown artist"}</p></div>
      {url ? <audio ref={audio} src={url} controls aria-label={`Playback controls for ${track.title ?? track.filename}`} className="h-10 w-full sm:w-80" onError={() => setErr("Browser cannot play this audio format")} /> : <span role="status" className="text-xs text-neutral-400">{err ?? "Loading audio…"}</span>}
      <button className="ex-button ex-button--sm ex-button--secondary" disabled={track.extension !== ".mp3"} onClick={onEdit}>Edit metadata</button>
      {isAdmin && <button className="ex-button ex-button--sm ex-button--secondary" onClick={onRename}>Rename file</button>}
      <button className="ex-button ex-button--sm ex-button--secondary" onClick={onClose} aria-label="Close player">Close</button>
      {err && url && <p role="alert" className="w-full text-xs text-red-400">{err}</p>}
    </div>
  </section>;
}

function NavButton({ item, index, active, onClick }: { item: { id: Tab; label: string }; index: number; active: boolean; onClick: () => void }) {
  return <button className="ex-nav__item" aria-current={active ? "page" : undefined} onClick={onClick}><span className="ex-nav__index" aria-hidden="true">{String(index).padStart(2, "0")}</span>{item.label}</button>;
}

function Auth({ authed, onChange }: { authed: boolean; onChange: (v: boolean) => void }) {
  const [open, setOpen] = useState(false);
  const [u, setU] = useState("admin");
  const [p, setP] = useState("");
  const [err, setErr] = useState<string | null>(null);
  if (authed) return <button className="ex-button ex-button--secondary ex-button--sm" onClick={() => { setToken(null); onChange(false); }}>Log out</button>;
  return <div className="relative" onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}><button className="ex-button ex-button--sm" aria-expanded={open} aria-controls="login-form" onClick={() => setOpen(!open)}>Log in</button>{open && (
    <form id="login-form" className="absolute right-0 z-30 mt-2 w-64 space-y-3 border border-neutral-700 bg-neutral-900 p-4 shadow-xl" onSubmit={async (e) => { e.preventDefault(); setErr(null); try { const { token } = await api.login(u, p); setToken(token); onChange(true); setOpen(false); } catch { setErr("Invalid credentials"); } }}>
      <Field label="Username" value={u} onChange={setU} />
      <Field label="Password" value={p} onChange={setP} type="password" />
      {err && <p role="alert" className="text-xs text-red-400">{err}</p>}
      <button className="ex-button w-full">Sign in</button>
    </form>
  )}</div>;
}

function Overview({ onLibrary, onReview }: { onLibrary: () => void; onReview: () => void }) {
  const [stats, setStats] = useState<Statistics | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { Promise.all([api.statistics(), api.status()]).then(([s, st]) => { setStats(s); setStatus(st); }).catch((e) => setErr(String(e))); }, []);
  if (err) return <p role="alert" className="ex-card text-red-400">Backend unreachable: {err}</p>;
  if (!stats || !status) return <p role="status" className="ex-card text-neutral-400">Loading library summary…</p>;
  return <div className="space-y-6">
    <div className="ex-page-head"><p className="ex-kicker">Workspace overview</p><h1 className="ex-page-title">Your music, clearly organised.</h1><p className="ex-page-copy">Scan, identify, review and apply metadata from one workspace.</p></div>
    <section className="ex-card flex flex-col justify-between gap-5 sm:flex-row sm:items-end">
      <div><h2 className="text-lg font-semibold">Continue your work</h2><p className="mt-2 max-w-xl text-sm leading-6 text-neutral-400">Browse indexed tracks or review saved proposals. Changes reach music files only after approval and guarded apply.</p></div>
      <div className="flex flex-wrap gap-2"><button className="ex-button" onClick={onLibrary}>Open library</button><button className="ex-button ex-button--secondary" onClick={onReview}>Review queue</button></div>
    </section>
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-neutral-700 bg-neutral-700 sm:grid-cols-3 lg:grid-cols-4">
      <Stat label="Tracks" value={stats.total_tracks} /><Stat label="Artists" value={stats.total_artists} /><Stat label="Albums" value={stats.total_albums} /><Stat label="Duration" value={`${Math.round(stats.total_duration_seconds / 3600).toLocaleString()} hr`} /><Stat label="Storage" value={`${(stats.total_size_bytes / 1e9).toFixed(2)} GB`} /><Stat label="Missing metadata" value={stats.missing_metadata} /><Stat label="Missing artwork" value={stats.missing_artwork} /><Stat label="AI mode" value={status.ai_mode.replaceAll("_", " ")} />
    </div>
    <p className="text-xs text-neutral-500">Metadata writes: {status.metadata_write_enabled ? "enabled" : "disabled — applying requires server enablement"}</p>
  </div>;
}

function Stat({ label, value }: { label: string; value: string | number }) {
  return <div className="ex-stat"><span className="ex-stat__label">{label}</span><strong className="ex-stat__value">{typeof value === "number" ? value.toLocaleString() : value}</strong></div>;
}

function Library({ authed, isAdmin, onOpen, onRename, onPlay }: { authed: boolean; isAdmin: boolean; onOpen: (id: number) => void; onRename: (id: number) => void; onPlay: (track: Track) => void }) {
  const [tracks, setTracks] = useState<Track[]>([]); const [total, setTotal] = useState(0); const [q, setQ] = useState(""); const [scan, setScan] = useState<Scan | null>(null); const [err, setErr] = useState<string | null>(null); const [analysing, setAnalysing] = useState<number | null>(null);
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState(""); const [names, setNames] = useState<"all" | "suspect">("all"); const [letter, setLetter] = useState<string | null>(null); const [letters, setLetters] = useState<string[]>([]);
  const requestId = useRef(0);
  const [batch, setBatch] = useState<BatchRun | null>(null); const [autoApply, setAutoApply] = useState(false);
  const [scope, setScope] = useState<ReviewScope>("not_approved");
  const [eligibility, setEligibility] = useState<ScanEligibility | null>(null);
  const load = (search = query, pageOffset = offset, nameFilter = names, initial = letter) => {
    const request = ++requestId.current;
    return api.tracks(search, pageOffset, nameFilter, initial).then((p) => {
      if (request !== requestId.current) return;
      setTracks(p.items); setTotal(p.total); setLetters(p.letters); setOffset(pageOffset);
      setQuery(search); setNames(nameFilter); setLetter(initial); setErr(null);
    }).catch((e) => { if (request === requestId.current) setErr(String(e)); });
  };
  useEffect(() => { load("", 0, "all", null); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  const search = () => void load(q.trim(), 0, names, null);
  const chooseLetter = (next: string | null) => void load(query, 0, names, next);
  const chooseNames = (next: "all" | "suspect") => void load(query, 0, next, null);
  useEffect(() => { api.latestBatch().then(setBatch).catch((e) => setErr(String(e))); api.scanEligibility().then(setEligibility).catch((e) => setErr(String(e))); }, []);
  const runScan = async () => { setErr(null); try { let s = await api.startScan(); setScan(s); while (s.status === "running") { await new Promise((r) => setTimeout(r, 1000)); s = await api.scan(s.id); setScan(s); } await load(); setEligibility(await api.scanEligibility()); } catch (e) { setErr(String(e)); } };
  const analyse = async (id: number) => { setErr(null); setAnalysing(id); try { await api.analyse(id); onOpen(id); } catch (e) { setErr(String(e)); } finally { setAnalysing(null); } };
  useEffect(() => { if (!batch || batch.status !== "running") return; const timer = window.setInterval(() => api.batch(batch.id).then(setBatch).catch((e) => setErr(String(e))), 2000); return () => window.clearInterval(timer); }, [batch?.id, batch?.status]);
  const startBatch = async () => { setErr(null); try { setBatch(await api.startBatch(autoApply, scope)); } catch (e) { setErr(String(e)); } };
  useEffect(() => { if (batch && batch.status !== "running") api.scanEligibility().then(setEligibility).catch((e) => setErr(String(e))); }, [batch?.status]);
  return <div className="space-y-4">
    <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between"><div><p className="ex-kicker">Library</p><h1 className="ex-page-title">{total.toLocaleString()} tracks</h1><p className="ex-page-copy">Search, scan or start metadata review.</p></div><div className="flex flex-wrap gap-2"><label className="sr-only" htmlFor="track-search">Search music</label><input id="track-search" className="ex-field px-3 py-2 text-sm" placeholder="Search names, metadata or path" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} /><button className="rounded-lg border border-neutral-700 px-3 py-2 text-sm hover:bg-neutral-800" onClick={search}>Search</button><button className="rounded-lg bg-indigo-600 px-3 py-2 text-sm hover:bg-indigo-500 disabled:opacity-40" onClick={runScan} disabled={!authed || scan?.status === "running"}>{scan?.status === "running" ? "Scanning…" : "Scan library"}</button></div></div>
    <label className="flex w-fit items-center gap-2 text-sm"><input type="checkbox" checked={names === "suspect"} onChange={(e) => chooseNames(e.target.checked ? "suspect" : "all")} />Unknown or suspicious names</label>
    <p className="text-xs text-neutral-500">Finds missing names, placeholders, and visibly damaged, code-like or consonant-heavy names. Review results before changing metadata.</p>
    <div className="ex-card ex-card--quiet flex flex-wrap items-center gap-3 text-sm"><label className="flex items-center gap-2">AI scan<select className="ex-field px-3 py-2" value={scope} onChange={(e) => setScope(e.target.value as ReviewScope)}><option value="not_approved">Not approved</option><option value="new">New files from latest scan</option><option value="never_changed">Never changed by app</option><option value="previously_approved">Changed / approved before</option><option value="all">All MP3 files</option><option value="force_all">Re-analyse everything (incl. approved)</option></select></label><button onClick={startBatch} disabled={!authed || batch?.status === "running" || eligibility?.[scope] === 0} className="rounded-lg bg-indigo-600 px-3 py-2 hover:bg-indigo-500 disabled:opacity-50">Start AI review{eligibility ? ` (${eligibility[scope].toLocaleString()})` : ""}</button><label className="flex items-center gap-2"><input type="checkbox" checked={autoApply} onChange={(e) => setAutoApply(e.target.checked)} />Auto apply verified fixes (skip manual review)</label><span className="text-xs text-neutral-400">Default skips current file versions already approved. Auto apply requires enabled writes and high confidence.</span></div>
    {batch && <p role="status" className="text-xs text-neutral-300">Batch {batch.status}: {batch.processed}/{batch.total} analysed · {batch.proposed} proposals · {batch.applied} applied · {batch.errors} errors{batch.message ? ` · ${batch.message}` : ""}</p>}
    {scan && <p className="text-xs text-neutral-400">{scan.status}: {scan.files_new} new · {scan.files_updated} updated · {scan.files_skipped} skipped{scan.errors ? ` · ${scan.errors} errors` : ""}</p>}
    {err && <p role="alert" className="text-sm text-red-400">{err}</p>}
    <div className="flex items-start gap-2"><div className="min-w-0 flex-1 overflow-x-auto rounded-2xl border border-neutral-800"><table className="w-full text-left text-sm"><thead className="bg-neutral-900 text-xs uppercase tracking-wide text-neutral-500"><tr><th className="px-4 py-3">Track</th><th className="px-4 py-3">Artist</th><th className="px-4 py-3">Album</th><th className="px-4 py-3">Status</th><th className="px-4 py-3 text-right">Action</th></tr></thead><tbody>{tracks.map((t) => <tr key={t.id} className="border-t border-neutral-800 hover:bg-neutral-900/70"><td className="px-4 py-3"><button className="text-left font-medium hover:text-indigo-300" onClick={() => onOpen(t.id)}>{t.title ?? t.filename}</button><div className="mt-1 max-w-xs truncate text-xs text-neutral-500">{t.relative_path}</div></td><td className="px-4 py-3 text-neutral-300">{t.artist ?? "—"}</td><td className="px-4 py-3 text-neutral-300">{t.album ?? "—"}</td><td className="px-4 py-3">{t.issues.length ? <span className="text-amber-300">{t.issues.length} issue{t.issues.length === 1 ? "" : "s"}</span> : <span className="text-emerald-300">Ready</span>}</td><td className="px-4 py-3 text-right"><div className="flex justify-end gap-2"><button className="rounded-md border border-neutral-700 px-2 py-1 text-xs hover:bg-neutral-800 disabled:opacity-50" disabled={!authed} onClick={() => onPlay(t)}>Play</button>{isAdmin && <button className="rounded-md border border-neutral-700 px-2 py-1 text-xs hover:bg-neutral-800" onClick={() => onRename(t.id)}>Rename file</button>}<button className="rounded-md border border-indigo-500/50 px-2 py-1 text-xs text-indigo-200 hover:bg-indigo-500/10 disabled:opacity-50" disabled={!authed || analysing === t.id} onClick={() => analyse(t.id)}>{analysing === t.id ? "Analysing…" : "Start AI review"}</button></div></td></tr>)}{tracks.length === 0 && <tr><td colSpan={5} className="p-8 text-center text-neutral-500">{query || names === "suspect" || letter ? "No matching tracks." : "No tracks. Run a scan."}</td></tr>}</tbody></table></div><LetterWheel letters={letters} selected={letter} onChoose={chooseLetter} /></div><div className="flex items-center justify-between text-sm text-neutral-300"><button className="rounded-lg border border-neutral-700 px-3 py-2 disabled:opacity-40" disabled={offset === 0} onClick={() => load(query, Math.max(0, offset - 100))}>Previous</button><span>{total ? `${offset + 1}–${Math.min(offset + tracks.length, total)} of ${total}` : "0 tracks"}</span><button className="rounded-lg border border-neutral-700 px-3 py-2 disabled:opacity-40" disabled={offset + tracks.length >= total} onClick={() => load(query, offset + 100)}>Next</button></div>
  </div>;
}

function LetterWheel({ letters, selected, onChoose }: { letters: string[]; selected: string | null; onChoose: (letter: string | null) => void }) {
  const rail = useRef<HTMLElement>(null);
  const drag = useRef<{ y: number; top: number; moved: boolean } | null>(null);
  const suppressClick = useRef(false);
  useEffect(() => {
    const element = rail.current;
    const active = element?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (element && active) element.scrollTop = active.offsetTop - element.offsetTop - (element.clientHeight - active.clientHeight) / 2;
  }, [selected, letters]);
  const entries = [null, ...letters];
  return <nav ref={rail} aria-label="Jump to track letter" className="letter-wheel sticky top-20 w-12 shrink-0 rounded-xl border border-neutral-800 bg-neutral-900 p-1"
    onPointerDown={(event) => { if (event.pointerType === "mouse" && event.button !== 0) return; suppressClick.current = false; drag.current = { y: event.clientY, top: event.currentTarget.scrollTop, moved: false }; }}
    onPointerMove={(event) => { if (!drag.current) return; const delta = event.clientY - drag.current.y; if (Math.abs(delta) > 4) drag.current.moved = true; if (drag.current.moved) event.currentTarget.scrollTop = drag.current.top - delta; }}
    onPointerUp={() => { suppressClick.current = !!drag.current?.moved; drag.current = null; }}
    onPointerCancel={() => { drag.current = null; }}>
    {entries.map((value) => <button key={value ?? "all"} type="button" className="letter-wheel__item block w-full rounded text-center text-sm hover:bg-neutral-800 aria-pressed:bg-indigo-600" aria-pressed={selected === value}
      aria-label={value === null ? "All letters" : value === "#" ? "Symbols" : `Names starting with ${value}`}
      title={value === null ? "All" : value === "#" ? "Symbols" : value}
      onClick={() => { if (!suppressClick.current) onChoose(value); suppressClick.current = false; }}>{value ?? "All"}</button>)}
  </nav>;
}

function BrowserImage({ path, name }: { path: string; name: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl: string | null = null;
    api.browserImageBlob(path, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(blob);
      setUrl(objectUrl);
    }).catch(() => {});
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [path]);
  return <><button type="button" className="h-12 w-12 shrink-0 overflow-hidden rounded border border-neutral-700" disabled={!url} onClick={() => dialog.current?.showModal()} aria-label={`View ${name}`}>
    {url ? <img src={url} alt="" className="h-full w-full object-cover" /> : <span aria-hidden="true">▧</span>}
  </button>{url && <dialog ref={dialog} aria-label={`Preview ${name}`} className="max-h-[90vh] max-w-[90vw] rounded-xl border border-neutral-700 bg-neutral-950 p-4 text-white backdrop:bg-black/80"><div className="mb-3 flex items-center justify-between gap-4"><span className="break-all text-sm">{name}</span><button className="ex-button ex-button--sm ex-button--secondary" onClick={() => dialog.current?.close()}>Close</button></div><img src={url} alt={name} className="max-h-[75vh] max-w-full object-contain" /></dialog>}</>;
}

function Browser({ authed, isAdmin, onOpen, onEdit, onRename, onPlay }: { authed: boolean; isAdmin: boolean; onOpen: (id: number) => void; onEdit: (id: number) => void; onRename: (id: number) => void; onPlay: (track: Track) => void }) {
  const [page, setPage] = useState<BrowserPage | null>(null);
  const [linkedFolders, setLinkedFolders] = useState<{ path: string; available: boolean }[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const load = async (path: string) => { setBusy(true); setErr(null); try { setPage(await api.browse(path)); } catch (error) { setErr(String(error)); } finally { setBusy(false); } };
  useEffect(() => { if (authed) { void load(""); void api.linkedFolders().then((result) => setLinkedFolders(result.items)).catch(() => setLinkedFolders([])); } else { setPage(null); setLinkedFolders([]); } /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [authed]);
  const parts = page?.path ? page.path.split("/") : [];
  const play = async (id: number) => { try { onPlay(await api.track(id)); } catch (error) { setErr(String(error)); } };
  return <div className="space-y-4"><div><p className="ex-kicker">Library folders</p><h1 className="ex-page-title">Browser</h1><p className="ex-page-copy">Navigate folders as they appear in linked music library.</p></div>
    {!authed && <p className="ex-card text-sm text-neutral-400">Log in to browse folders.</p>}
    {err && <p role="alert" className="text-sm text-red-400">{err}</p>}
    {page && <>{linkedFolders.length > 0 && <nav aria-label="Linked folders" className="flex flex-wrap gap-2">{linkedFolders.map((folder) => <button key={folder.path} className="ex-button ex-button--sm ex-button--secondary" disabled={!folder.available} onClick={() => void load(folder.path)}>{folder.path}</button>)}</nav>}<nav aria-label="Folder path" className="flex flex-wrap items-center gap-2 text-sm"><button className="text-indigo-300 hover:underline" onClick={() => void load("")}>Music</button>{parts.map((part, index) => <span key={index} className="flex items-center gap-2"><span aria-hidden="true">/</span><button className="text-indigo-300 hover:underline" onClick={() => void load(parts.slice(0, index + 1).join("/"))}>{part}</button></span>)}</nav>
      <div className="overflow-hidden rounded-2xl border border-neutral-800">{page.entries.map((entry) => <div key={entry.path} className="flex min-h-12 items-center gap-3 border-b border-neutral-800 px-4 py-2 last:border-b-0">
        {entry.kind === "image" && <BrowserImage path={entry.path} name={entry.name} />}
        {entry.kind === "folder" || entry.track_id ? <button className="min-w-0 flex-1 truncate text-left text-sm hover:text-indigo-300" onClick={() => entry.kind === "folder" ? void load(entry.path) : entry.track_id && onOpen(entry.track_id)}><span aria-hidden="true" className="mr-2">{entry.kind === "folder" ? "▸" : "♪"}</span>{entry.name}</button> : <span className="min-w-0 flex-1 truncate text-sm">{entry.name}</span>}
        {entry.track_id && <div className="flex shrink-0 flex-wrap gap-2"><button className="ex-button ex-button--sm ex-button--secondary" onClick={() => void play(entry.track_id!)}>Play</button><button className="ex-button ex-button--sm ex-button--secondary" disabled={!entry.name.toLowerCase().endsWith(".mp3")} title={entry.name.toLowerCase().endsWith(".mp3") ? "Edit metadata" : "MP3 metadata editing only"} onClick={() => onEdit(entry.track_id!)}>Edit metadata</button>{isAdmin && <button className="ex-button ex-button--sm ex-button--secondary" onClick={() => onRename(entry.track_id!)}>Rename file</button>}</div>}
      </div>)}{page.entries.length === 0 && <p className="p-5 text-sm text-neutral-400">Folder is empty.</p>}</div>
      {busy && <p role="status" className="text-xs text-neutral-400">Loading folder…</p>}
    </>}
  </div>;
}

function Duplicates({ authed, onOpen }: { authed: boolean; onOpen: (id: number) => void }) {
  const [recordingsOpen, setRecordingsOpen] = useState(true);
  const [audioRun, setAudioRun] = useState<AudioRun | null>(null);
  const [audioGroups, setAudioGroups] = useState<AudioDuplicateGroup[]>([]);
  const [exactGroups, setExactGroups] = useState<ExactDuplicateGroup[]>([]);
  const [quarantineSettings, setQuarantineSettings] = useState<QuarantineSettings | null>(null);
  const [busyFile, setBusyFile] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const refresh = () => Promise.all([api.latestAudioScan(), api.audioDuplicates(), api.exactDuplicates()]).then(([run, audio, exact]) => { setAudioRun(run); setAudioGroups(audio.groups); setExactGroups(exact.groups); }).catch((error) => setErr(String(error)));
  useEffect(() => { void refresh(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  useEffect(() => { if (authed) void api.quarantineSettings().then(setQuarantineSettings).catch(() => setQuarantineSettings(null)); }, [authed]);
  useEffect(() => { if (!audioRun || audioRun.status !== "running") return; const timer = window.setInterval(() => void refresh(), 2000); return () => window.clearInterval(timer); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [audioRun?.id, audioRun?.status]);
  const start = async () => { setErr(null); try { setAudioRun(await api.startAudioScan()); } catch (error) { setErr(String(error)); } };
  const removeExact = async (item: ExactDuplicateGroup["tracks"][number], keeper: ExactDuplicateGroup["tracks"][number]) => {
    if (!window.confirm(`Move ${item.relative_path} to recoverable quarantine? Keep ${keeper.relative_path}.`)) return;
    setBusyFile(item.id); setErr(null);
    try { await api.quarantineTrack(item.id, "duplicate", keeper.id); await refresh(); }
    catch (error) { setErr(String(error)); }
    finally { setBusyFile(null); }
  };
  return <div className="space-y-5"><div className="flex flex-wrap items-end justify-between gap-3"><div><p className="ex-kicker">Review</p><h1 className="ex-page-title">Duplicates</h1><p className="ex-page-copy">Compare copies before deciding which one to keep.</p></div><button className="ex-button ex-button--sm" disabled={!authed || audioRun?.status === "running"} onClick={start}>Find audio duplicates</button></div>
    {err && <p role="alert" className="text-sm text-red-400">{err}</p>}
    {audioRun && <p role="status" className="text-xs text-neutral-400">Fingerprint scan {audioRun.status}: {audioRun.processed}/{audioRun.total} · {audioRun.skipped} cached · {audioRun.failed} skipped or failed</p>}
    <section className="ex-card space-y-3"><button className="flex w-full items-center justify-between text-left" aria-expanded={recordingsOpen} onClick={() => setRecordingsOpen(!recordingsOpen)}><h2 className="text-lg font-semibold">Same recording</h2><span aria-hidden="true">{recordingsOpen ? "−" : "+"}</span></button>{recordingsOpen && <><p className="text-xs text-neutral-400">Local fingerprints match audio even when tags differ.</p>{audioGroups.map((group, index) => <div key={index} className="rounded-lg border border-neutral-800 p-3"><p className="mb-2 text-sm font-medium">{group.count} files</p>{group.tracks.map((item) => <button key={item.id} className="block text-left text-xs text-indigo-300 hover:underline" onClick={() => onOpen(item.id)}>{item.artist ?? "Unknown artist"} — {item.title ?? item.relative_path}</button>)}</div>)}{audioGroups.length === 0 && <p className="text-sm text-neutral-500">No matching recordings found.</p>}</>}</section>
    <section className="ex-card space-y-3"><h2 className="text-lg font-semibold">Exact files</h2><p className="text-xs text-neutral-400">Identical checksums. Choose one copy to keep. Each removal requires admin approval and can be restored in Settings.</p>{exactGroups.map((group) => <ExactGroup key={group.checksum} group={group} canRemove={Boolean(quarantineSettings?.song_deletion_enabled)} canSuggest={Boolean(quarantineSettings?.ai_duplicate_suggestions_enabled)} busyFile={busyFile} onOpen={onOpen} onRemove={removeExact} />)}{exactGroups.length === 0 && <p className="text-sm text-neutral-500">No exact duplicate files found.</p>}</section>
  </div>;
}

function ExactGroup({ group, canRemove, canSuggest, busyFile, onOpen, onRemove }: { group: ExactDuplicateGroup; canRemove: boolean; canSuggest: boolean; busyFile: number | null; onOpen: (id: number) => void; onRemove: (item: ExactDuplicateGroup["tracks"][number], keeper: ExactDuplicateGroup["tracks"][number]) => void }) {
  const [keeperId, setKeeperId] = useState(group.tracks[0].id);
  const [suggestion, setSuggestion] = useState<string | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const keeper = group.tracks.find((track) => track.id === keeperId) ?? group.tracks[0];
  const askAI = async () => { setSuggesting(true); setSuggestion(null); try { const result = await api.suggestDuplicateKeeper(group.checksum); setKeeperId(result.keep_track_id); setSuggestion(`${result.provider}: ${result.reason}`); } catch (error) { setSuggestion(String(error)); } finally { setSuggesting(false); } };
  return <div className="rounded-lg border border-neutral-800 p-3"><p className="mb-2 text-sm font-medium">{group.count} files</p><label className="text-xs">Keep copy <select className="ex-field ml-2 max-w-full px-2 py-1" value={keeper.id} onChange={(event) => setKeeperId(Number(event.target.value))}>{group.tracks.map((track) => <option value={track.id} key={track.id}>{track.relative_path}</option>)}</select></label>{canSuggest && <button className="ex-button ex-button--sm ex-button--secondary ml-2" disabled={suggesting} onClick={() => void askAI()}>{suggesting ? "Asking AI…" : "Suggest copy to keep"}</button>}{suggestion && <p role="status" className="mt-2 text-xs text-neutral-400">{suggestion}</p>}<div className="mt-3 space-y-2">{group.tracks.map((item) => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 text-xs"><button className="min-w-0 break-all text-left text-indigo-300 hover:underline" onClick={() => onOpen(item.id)}>{item.relative_path}</button>{item.id !== keeper.id && canRemove && <button className="ex-button ex-button--sm ex-button--secondary" disabled={busyFile !== null} onClick={() => onRemove(item, keeper)}>{busyFile === item.id ? "Moving…" : "Approve removal"}</button>}</div>)}</div></div>;
}

function TrackDetails({ trackId, authed, isAdmin, startEditing, startRenaming, onBack, onReview, onPlay, onRenamed }: { trackId: number; authed: boolean; isAdmin: boolean; startEditing: boolean; startRenaming: boolean; onBack: () => void; onReview: () => void; onPlay: (track: Track) => void; onRenamed: (track: Track) => void }) {
  const openEditor = useRef(startEditing);
  const openRenamer = useRef(startRenaming);
  const [track, setTrack] = useState<Track | null>(null);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [filenameDraft, setFilenameDraft] = useState("");
  const [draft, setDraft] = useState({ title: "", artist: "", album: "" });
  const [err, setErr] = useState<string | null>(null);
  const [canRemove, setCanRemove] = useState(false);
  const load = () => Promise.all([api.track(trackId), api.proposals(trackId)]).then(([t, p]) => { setTrack(t); setProposals(p); if (openEditor.current && t.extension === ".mp3") { openEditor.current = false; setDraft({ title: t.title ?? "", artist: t.artist ?? "", album: t.album ?? "" }); setEditing(true); } if (openRenamer.current && isAdmin) { openRenamer.current = false; setFilenameDraft(t.filename); setRenaming(true); } }).catch((e) => setErr(String(e)));
  useEffect(() => { openEditor.current = startEditing; openRenamer.current = startRenaming; setAnalysis(null); setEditing(false); setRenaming(false); void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [trackId]);
  useEffect(() => { if (authed) void api.quarantineSettings().then((settings) => setCanRemove(settings.song_deletion_enabled)).catch(() => setCanRemove(false)); }, [authed]);
  const removeSong = async () => { if (!track || !window.confirm(`Move ${track.relative_path} to recoverable quarantine?`)) return; setBusy(true); setErr(null); try { await api.quarantineTrack(track.id, "manual"); onBack(); } catch (error) { setErr(String(error)); } finally { setBusy(false); } };
  const analyse = async () => { setBusy(true); setErr(null); try { setAnalysis(await api.analyse(trackId)); await load(); } catch (e) { setErr(String(e)); } finally { setBusy(false); } };
  const startEdit = (values: { title?: string | number | null; artist?: string | number | null; album?: string | number | null }) => {
    setDraft({ title: String(values.title ?? track?.title ?? ""), artist: String(values.artist ?? track?.artist ?? ""), album: String(values.album ?? track?.album ?? "") });
    setEditing(true); setRenaming(false); setErr(null);
  };
  const startRename = () => { if (!track) return; setFilenameDraft(track.filename); setRenaming(true); setEditing(false); setErr(null); };
  const saveFilename = async (event: FormEvent) => {
    event.preventDefault();
    if (!track || !window.confirm(`Rename the real file from ${track.filename} to ${filenameDraft}?`)) return;
    setBusy(true); setErr(null);
    try { const updated = await api.renameTrack(track.id, filenameDraft); setTrack(updated); onRenamed(updated); setRenaming(false); await load(); }
    catch (error) { setErr(String(error)); }
    finally { setBusy(false); }
  };
  const saveManual = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await api.manualChange(trackId, { title: draft.title.trim(), artist: draft.artist.trim() || null, album: draft.album.trim() || null }); setEditing(false); setAnalysis(null); await load(); }
    catch (error) { setErr(String(error)); } finally { setBusy(false); }
  };
  const change = async (proposal: Proposal, action: "approve" | "approve_apply" | "apply") => {
    setBusy(true); setErr(null);
    try {
      if (action === "approve_apply" && !(await api.status()).metadata_write_enabled) throw new Error("Metadata writes are disabled");
      if (action !== "apply") await api.approve(proposal.id);
      if (action !== "approve") await api.apply(proposal.id);
    } catch (error) { setErr(String(error)); }
    finally { await load(); setBusy(false); }
  };
  const actions = (proposal: Proposal) => <div className="mt-4 flex flex-wrap gap-2 text-xs">
    {proposal.status === "proposed" && <><button disabled={!authed || busy || editing} onClick={() => void change(proposal, "approve")} className="rounded-lg bg-emerald-600 px-3 py-2 disabled:opacity-50">Approve for later</button><button disabled={!authed || busy || editing} onClick={() => void change(proposal, "approve_apply")} className="rounded-lg bg-indigo-600 px-3 py-2 disabled:opacity-50">Approve &amp; apply metadata</button></>}
    {proposal.status === "approved" && <button disabled={!authed || busy || editing} onClick={() => void change(proposal, "apply")} className="rounded-lg bg-indigo-600 px-3 py-2 disabled:opacity-50">Apply metadata</button>}
  </div>;
  if (err && !track) return <div className="space-y-3"><button onClick={onBack} className="text-sm text-indigo-300">← Back to library</button><p role="alert" className="text-red-400">{err}</p></div>;
  if (!track) return <p className="text-neutral-400">Loading track…</p>;
  const latest = proposals[0];
  const resultProposal = analysis?.proposal ? proposals.find((p) => p.id === analysis.proposal?.id) : null;
  return <div className="space-y-5">
    <button onClick={onBack} className="text-sm text-indigo-300 hover:text-indigo-200">← Back to library</button>
    <div className="flex flex-col justify-between gap-4 rounded-2xl border border-neutral-800 bg-neutral-900 p-5 sm:flex-row sm:items-start"><div><p className="ex-kicker">Track details</p><h1 className="ex-page-title">{track.title ?? track.filename}</h1><p className="mt-1 text-neutral-400">{track.artist ?? "Unknown artist"} · {track.album ?? "Unknown album"}</p><p className="mt-2 text-xs text-neutral-500">{track.relative_path}</p></div><div className="flex flex-wrap gap-2"><button className="rounded-lg border border-neutral-700 px-4 py-2 text-sm disabled:opacity-50" disabled={!authed} onClick={() => onPlay(track)}>Play</button><button className="rounded-lg border border-indigo-500/50 px-4 py-2 text-sm text-indigo-200 disabled:opacity-50" disabled={!authed || busy || track.extension !== ".mp3"} onClick={() => startEdit(latest && (latest.status === "proposed" || latest.status === "approved") ? latest.proposed : track)}>Edit metadata</button><button className="rounded-lg bg-indigo-600 px-4 py-2 text-sm hover:bg-indigo-500 disabled:opacity-50" disabled={!authed || busy} onClick={analyse}>{busy ? "Working…" : "Start AI metadata review"}</button>{canRemove && <button className="rounded-lg border border-red-500/50 px-4 py-2 text-sm text-red-200 disabled:opacity-50" disabled={busy} onClick={() => void removeSong()}>Move to quarantine</button>}</div></div>
    {isAdmin && <button className="ex-button ex-button--sm ex-button--secondary" disabled={busy} onClick={startRename}>Rename real file</button>}
    {err && <p role="alert" className="text-sm text-red-400">{err}</p>}
    {renaming && <form className="rounded-2xl border border-indigo-500/40 bg-neutral-900 p-5" onSubmit={saveFilename}><h3 className="font-medium">Rename real file</h3><p className="mt-1 text-xs text-neutral-400">Changes the file in its current folder. Keep the existing extension. Pending metadata proposals will be cleared.</p><label className="mt-4 block text-sm">File name<input className="ex-field mt-1 w-full px-3 py-2" value={filenameDraft} maxLength={255} onChange={(event) => setFilenameDraft(event.target.value)} required /></label><div className="mt-4 flex gap-2"><button className="ex-button ex-button--sm" disabled={busy || filenameDraft === track.filename}>Rename file</button><button type="button" className="ex-button ex-button--sm ex-button--secondary" disabled={busy} onClick={() => setRenaming(false)}>Cancel</button></div></form>}
    {editing && <form className="rounded-2xl border border-indigo-500/40 bg-neutral-900 p-5" onSubmit={saveManual}><h3 className="font-medium">Edit metadata</h3><div className="mt-4 grid gap-3 sm:grid-cols-3">{(["title", "artist", "album"] as const).map((field) => <label key={field} className="text-sm capitalize text-neutral-300">{field}<input className="mt-1 w-full rounded-lg border border-neutral-700 bg-neutral-950 px-3 py-2 text-sm text-neutral-100" value={draft[field]} onChange={(e) => setDraft({ ...draft, [field]: e.target.value })} maxLength={512} required={field === "title"} /></label>)}</div><div className="mt-4 flex gap-2"><button disabled={busy || !draft.title.trim()} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs disabled:opacity-50">Save for approval</button><button type="button" disabled={busy} onClick={() => setEditing(false)} className="rounded-lg border border-neutral-700 px-3 py-2 text-xs">Cancel</button></div></form>}
    <div className="grid gap-4 lg:grid-cols-2"><section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5"><h3 className="font-medium">Current metadata</h3><dl className="mt-4 grid grid-cols-2 gap-3 text-sm">{[["Title", track.title], ["Artist", track.artist], ["Album", track.album], ["Album artist", track.album_artist], ["Genre", track.genre], ["Year", track.year], ["Format", track.codec ?? track.extension], ["Duration", track.duration ? `${Math.round(track.duration)} sec` : null]].map(([label, value]) => <div key={String(label)}><dt className="text-xs text-neutral-500">{label}</dt><dd className="mt-1 text-neutral-200">{value ?? "—"}</dd></div>)}</dl></section><section className="space-y-4"><CoverArt track={track} authed={authed} /></section><section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5"><h3 className="font-medium">Latest proposal</h3>{latest ? <><ProposalCard proposal={latest} onReview={onReview} />{latest.id !== resultProposal?.id && actions(latest)}</> : <p className="mt-4 text-sm text-neutral-500">No proposal yet. Start AI metadata review or edit manually.</p>}</section></div>
    {analysis && <section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5">{analysis.ai_error && <p role="alert" className="mb-3 text-sm text-amber-300">AI provider unavailable ({analysis.ai_error}); deterministic lookup used.</p>}<div className="flex items-center justify-between"><h3 className="font-medium">Analysis result</h3><span className="text-xs text-neutral-500">{analysis.ai_provider ? `AI: ${analysis.ai_provider}` : "Deterministic search"}</span></div>{analysis.best ? <div className="mt-4 rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 text-sm"><p className="font-medium text-emerald-200">{analysis.best.confidence}% confidence · {analysis.best.source}</p><p className="mt-1">{analysis.best.artist} — {analysis.best.title} · {analysis.best.album ?? "Album unknown"}</p><p className="mt-2 text-xs text-neutral-400">{resultProposal ? "Proposal saved for review." : "No writable proposal saved."}</p></div> : <p className="mt-4 text-sm text-amber-300">No verified candidate reached review threshold.</p>}{resultProposal && actions(resultProposal)}<button disabled={!authed || busy || track.extension !== ".mp3"} onClick={() => startEdit(analysis.best ?? track)} className="mt-4 rounded-lg border border-indigo-500/50 px-3 py-2 text-xs text-indigo-200 disabled:opacity-50">Edit metadata manually</button></section>}{analysis && analysis.candidates.length > 1 && <section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5"><h3 className="font-medium">All candidates</h3><div className="mt-3 space-y-2">{analysis.candidates.map((c, i) => <div key={i} className="flex flex-wrap items-center gap-2 border-t border-neutral-800 py-2 text-sm"><span className="w-12 text-xs text-neutral-500">{c.confidence}%</span><span>{c.artist ?? "—"} — {c.title ?? "—"}</span><span className="text-xs text-neutral-500">{c.album ?? ""}{c.year ? ` · ${c.year}` : ""}</span>{i === 0 && <span className="ml-auto text-xs text-emerald-300">best</span>}</div>)}</div></section>}
  </div>;
}

function ProposalCard({ proposal, onReview }: { proposal: Proposal; onReview: () => void }) {
  return <div className="mt-4 space-y-3 text-sm"><div className="flex items-center justify-between"><span className="text-neutral-400">{proposal.source === "manual" ? "Manual edit" : `${proposal.source} · ${proposal.confidence}% confidence`}</span><span className={proposal.status === "applied" ? "text-emerald-300" : proposal.status === "rejected" ? "text-red-300" : "text-amber-300"}>{proposal.status}</span></div><div className="space-y-1">{Object.entries(proposal.proposed).map(([field, value]) => <div key={field} className="flex justify-between gap-4 border-t border-neutral-800 py-2"><span className="text-neutral-500">{field}</span><span>{String(value ?? "—")}</span></div>)}</div>{(proposal.status === "proposed" || proposal.status === "approved" || proposal.status === "rejected") && <button className="rounded-lg border border-indigo-500/50 px-3 py-2 text-xs text-indigo-200 hover:bg-indigo-500/10" onClick={onReview}>Open review queue</button>}</div>;
}

function ReviewQueue({ authed, onOpen }: { authed: boolean; onOpen: (id: number) => void }) {
  const [items, setItems] = useState<Proposal[]>([]); const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState<number | null>(null);
  const [bulkBusy, setBulkBusy] = useState(false); const [bulkMessage, setBulkMessage] = useState<string | null>(null);
  const [applyRun, setApplyRun] = useState<ApplyRun | null>(null);
  const [filter, setFilter] = useState<"pending" | "approved" | "history" | "all">("all");
  const [cohort, setCohort] = useState<ReviewScope>("all");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [draft, setDraft] = useState({ title: "", artist: "", album: "" });
  const load = () => api.changes().then(setItems).catch((e) => setErr(String(e)));
  useEffect(() => { load(); api.latestApplyRun().then(setApplyRun).catch((e) => setErr(String(e))); }, []);
  useEffect(() => {
    if (!applyRun || applyRun.status !== "running") return;
    const timer = window.setInterval(() => {
      api.applyRun(applyRun.id).then((run) => {
        setApplyRun(run);
        if (run.status !== "running") void load();
      }).catch((e) => setErr(String(e)));
    }, 2000);
    return () => window.clearInterval(timer);
  }, [applyRun?.id, applyRun?.status]);
  useEffect(() => { const timer = window.setInterval(() => { if (document.visibilityState === "visible" && editingId === null && busy === null && !bulkBusy) void load(); }, 10000); return () => window.clearInterval(timer); }, [editingId, busy, bulkBusy]);
  const act = async (id: number, fn: (id: number) => Promise<Proposal>) => { setBusy(id); setErr(null); try { await fn(id); await load(); } catch (e) { setErr(String(e)); } finally { setBusy(null); } };
  const startEdit = (p: Proposal) => { setEditingId(p.id); const values = p.status === "applied" || p.status === "rolled_back" ? p.track : p.proposed; setDraft({ title: String(values.title ?? ""), artist: String(values.artist ?? ""), album: String(values.album ?? "") }); setErr(null); };
  const saveEdit = async (e: FormEvent) => { e.preventDefault(); if (editingId === null) return; const item = items.find((p) => p.id === editingId); if (!item) return; setBusy(editingId); setErr(null); try { const values = { title: draft.title, artist: draft.artist.trim() || null, album: draft.album.trim() || null }; if (item.status === "applied" || item.status === "rolled_back") await api.manualChange(item.track_id, values); else await api.editChange(editingId, values); setEditingId(null); await load(); } catch (error) { setErr(String(error)); } finally { setBusy(null); } };
  const reanalyse = async (p: Proposal) => { setBusy(p.id); setErr(null); try { await api.analyse(p.track_id); await load(); setBulkMessage(`Reanalysed ${p.track.filename}.`); } catch (error) { setErr(String(error)); } finally { setBusy(null); } };
  const reviewAll = async (fn: (ids: number[]) => Promise<{ updated: number }>, action: string) => { setBulkBusy(true); setErr(null); setBulkMessage(null); try { const result = await fn(cohortItems.filter((item) => item.status === "proposed").map((item) => item.id)); setBulkMessage(`${action} ${result.updated} proposals.`); if (action === "Approved" && cohort === "not_approved") { setCohort("all"); setFilter("approved"); } await load(); } catch (e) { setErr(String(e)); } finally { setBulkBusy(false); } };
  const applyAll = async () => { setBulkBusy(true); setErr(null); setBulkMessage(null); try { setApplyRun(await api.applyApproved(cohortItems.filter((item) => item.status === "approved").map((item) => item.id))); } catch (e) { setErr(String(e)); } finally { setBulkBusy(false); } };
  const applying = applyRun?.status === "running";
  const cohortItems = items.filter((item) => cohort === "all" || (cohort === "new" ? item.review?.new_file : cohort === "not_approved" ? item.review?.not_approved : cohort === "never_changed" ? item.review?.never_changed : item.review?.previously_approved));
  const approvedCount = cohortItems.filter((item) => item.status === "approved").length;
  const proposedCount = cohortItems.filter((item) => item.status === "proposed").length;
  const historyCount = cohortItems.length - approvedCount - proposedCount;
  const visibleItems = cohortItems.filter((item) => filter === "all" || (filter === "pending" ? item.status === "proposed" : filter === "approved" ? item.status === "approved" : item.status !== "proposed" && item.status !== "approved"));
  return <div className="space-y-4"><div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end"><div><p className="ex-kicker">Changes</p><h1 className="ex-page-title">Review queue</h1><p className="ex-page-copy">Check each proposal, correct metadata, then approve and apply.</p></div><div className="flex flex-wrap gap-2"><button disabled={!authed || bulkBusy || applying || busy !== null || editingId !== null || proposedCount === 0} onClick={() => reviewAll(api.approveAll, "Approved")} className="rounded-lg bg-emerald-600 px-4 py-2 text-sm hover:bg-emerald-500 disabled:opacity-50">Approve all ({proposedCount})</button><button disabled={!authed || bulkBusy || applying || busy !== null || editingId !== null || proposedCount === 0} onClick={() => reviewAll(api.rejectAll, "Rejected")} className="rounded-lg border border-red-500/50 px-4 py-2 text-sm text-red-200 hover:bg-red-500/10 disabled:opacity-50">Reject all ({proposedCount})</button><button aria-describedby="bulk-fix-help" disabled={!authed || bulkBusy || applying || busy !== null || editingId !== null || approvedCount === 0} onClick={applyAll} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm hover:bg-indigo-500 disabled:opacity-50">{applying ? "Applying…" : `Apply metadata to all (${approvedCount})`}</button></div></div><p id="bulk-fix-help" className="text-xs text-neutral-500">Approval saves the decision. Apply metadata writes tags to music files. Bulk actions affect only the selected file filter.</p><div className="flex flex-wrap items-center gap-2 border-b border-neutral-800 pb-3"><label className="flex items-center gap-2 text-sm text-neutral-300">Files<select className="ex-field px-3 py-2" value={cohort} onChange={(e) => setCohort(e.target.value as ReviewScope)}><option value="not_approved">Not approved</option><option value="new">New files from latest scan</option><option value="never_changed">Never changed by app</option><option value="previously_approved">Changed / approved before</option><option value="all">All files</option></select></label>{([ ["pending", "Needs review", proposedCount], ["approved", "Approved", approvedCount], ["history", "History", historyCount], ["all", "All", cohortItems.length] ] as const).map(([key, label, count]) => <button key={key} className="ex-button ex-button--sm ex-button--secondary" aria-pressed={filter === key} onClick={() => setFilter(key)}>{label} ({count})</button>)}<button className="ex-button ex-button--sm ex-button--ghost" disabled={busy !== null || bulkBusy || applying || editingId !== null} onClick={() => void load()}>Refresh</button><span className="ml-auto text-xs text-neutral-500">Updates every 10 seconds</span></div>{applyRun && <p role="status" className="text-sm text-indigo-200">Bulk apply {applyRun.status}: {applyRun.processed}/{applyRun.total} processed · {applyRun.applied} applied · {applyRun.skipped} stale/skipped · {applyRun.failed} failed{applyRun.message ? ` · ${applyRun.message}` : ""}</p>}{bulkMessage && <p role="status" className="text-sm text-emerald-300">{bulkMessage}</p>}{err && <p role="alert" className="text-sm text-red-400">{err}</p>}<div className="space-y-3">{visibleItems.map((p) => <article key={p.id} className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5"><div className="flex flex-col justify-between gap-3 sm:flex-row"><button className="text-left" onClick={() => onOpen(p.track_id)}><h3 className="font-medium hover:text-indigo-300">{p.track.title ?? p.track.filename}</h3><p className="mt-1 text-xs text-neutral-500">{p.track.artist ?? "Unknown artist"} · {p.track.relative_path}</p></button><span className="text-sm text-amber-300">{p.source === "manual" ? "Manual edit" : `${p.confidence}%`} · {p.status}</span></div>{editingId === p.id ? <form className="mt-4 grid gap-3 sm:grid-cols-3" onSubmit={saveEdit}>{(["title", "artist", "album"] as const).map((field) => <label key={field} className="text-sm capitalize text-neutral-300">{field}<input className="mt-1 w-full rounded-lg border border-neutral-700 bg-neutral-950 px-3 py-2 text-sm text-neutral-100 focus:border-indigo-400 focus:outline-none" value={draft[field]} onChange={(e) => setDraft({ ...draft, [field]: e.target.value })} maxLength={512} required={field === "title"} /></label>)}<div className="flex items-end gap-2"><button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs hover:bg-indigo-500 disabled:opacity-50" disabled={busy !== null || !draft.title.trim()}>Save correction</button><button type="button" className="rounded-lg border border-neutral-700 px-3 py-2 text-xs hover:bg-neutral-800" disabled={busy !== null} onClick={() => setEditingId(null)}>Cancel</button></div></form> : <div className="mt-4 grid gap-2 sm:grid-cols-2">{Object.entries(p.proposed).map(([field, value]) => <div key={field} className="rounded-lg bg-neutral-950 p-3 text-sm"><span className="text-xs text-neutral-500">{field}</span><div className="mt-1">{String(value ?? "—")}</div></div>)}</div>}{p.error && <p className="mt-3 text-sm text-red-400">{p.error}</p>}<div className="mt-4 flex flex-wrap gap-2">{editingId !== p.id && <button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => startEdit(p)} className="rounded-lg border border-indigo-500/50 px-3 py-2 text-xs text-indigo-200 hover:bg-indigo-500/10 disabled:opacity-50">Edit metadata</button>}{p.status === "proposed" && <><button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => act(p.id, api.approve)} className="rounded-lg bg-emerald-600 px-3 py-2 text-xs hover:bg-emerald-500 disabled:opacity-50">Approve for later</button><button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => act(p.id, api.reject)} className="rounded-lg border border-red-500/50 px-3 py-2 text-xs text-red-200 hover:bg-red-500/10 disabled:opacity-50">Reject</button></>}{p.status === "approved" && <button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => act(p.id, api.apply)} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs hover:bg-indigo-500 disabled:opacity-50">Apply metadata</button>}{(p.status === "applied" || p.status === "rolled_back") && <button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => void reanalyse(p)} className="rounded-lg border border-indigo-500/50 px-3 py-2 text-xs text-indigo-200 hover:bg-indigo-500/10 disabled:opacity-50">Reanalyse</button>}{p.status === "applied" && <button disabled={!authed || busy !== null || bulkBusy || applying || editingId !== null} onClick={() => act(p.id, api.rollback)} className="rounded-lg border border-neutral-700 px-3 py-2 text-xs hover:bg-neutral-800 disabled:opacity-50">Rollback</button>}</div></article>)}{visibleItems.length === 0 && <div className="ex-card text-center text-sm text-neutral-400">{items.length === 0 ? "No proposals yet. Open a track and start AI review." : filter === "pending" ? "Nothing needs review right now." : "No changes in this view."}</div>}</div></div>;
}

function Consolidate({ authed, onReview }: { authed: boolean; onReview: () => void }) {
  const [field, setField] = useState<"artist" | "album">("artist");
  const [data, setData] = useState<ConsolidationResult | null>(null);
  const [ai, setAi] = useState<AiSuggestions | null>(null);
  const [canonical, setCanonical] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<Record<string, Set<string>>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [aiBusy, setAiBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => api.consolidation(field).then(setData).catch((e) => setErr(String(e)));
  useEffect(() => { setAi(null); setCanonical({}); setSelected({}); load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [field]);
  const chosen = (group: NameGroup) => canonical[group.members_key] ?? group.suggested;
  const pick = (group: NameGroup, name: string) => {
    setCanonical((prev) => ({ ...prev, [group.members_key]: name }));
    setSelected((prev) => {
      const set = new Set(prev[group.members_key] ?? group.variants.filter((v) => v.name !== chosen(group)).map((v) => v.name));
      set.delete(name);
      set.add(chosen(group));
      return { ...prev, [group.members_key]: set };
    });
  };
  const toggle = (group: NameGroup, name: string) => {
    setSelected((prev) => {
      const set = new Set(prev[group.members_key] ?? group.variants.filter((v) => v.name !== chosen(group)).map((v) => v.name));
      if (set.has(name)) set.delete(name); else set.add(name);
      return { ...prev, [group.members_key]: set };
    });
  };
  const merge = async (group: NameGroup) => {
    const canon = chosen(group);
    const variants = [...(selected[group.members_key] ?? new Set(group.variants.map((v) => v.name)))].filter((v) => v !== canon);
    if (!variants.length) { setErr("Select at least one variant to merge"); return; }
    setBusyKey(group.members_key); setErr(null); setMsg(null);
    try {
      const result = await api.mergeNames(field, canon, variants, group.artist_name);
      setMsg(`Merged ${variants.length} variant${variants.length === 1 ? "" : "s"} into “${canon}” — ${result.proposals_created} proposal${result.proposals_created === 1 ? "" : "s"} created for review.`);
      await load();
    } catch (e) { setErr(String(e)); } finally { setBusyKey(null); }
  };
  const dismiss = async (group: NameGroup) => {
    setBusyKey(group.members_key); setErr(null); setMsg(null);
    try { await api.dismissGroup(field, group.members_key); setMsg("Group dismissed."); await load(); }
    catch (e) { setErr(String(e)); } finally { setBusyKey(null); }
  };
  const undoMerge = async (id: number) => {
    setBusyKey(String(id)); setErr(null);
    try { await api.removeMerge(field, id); setMsg("Merge decision removed."); await load(); }
    catch (e) { setErr(String(e)); } finally { setBusyKey(null); }
  };
  const runAi = async () => {
    setAiBusy(true); setErr(null); setMsg(null);
    try { setAi(await api.aiSuggestions(field)); }
    catch (e) { setErr(`${e}. Deterministic groups above are unaffected.`); setAi(null); }
    finally { setAiBusy(false); }
  };
  const groups = data?.groups ?? [];
  return <div className="space-y-5">
    <div className="ex-page-head flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
      <div><p className="ex-kicker">Consolidation</p><h1 className="ex-page-title">Merge similar names</h1><p className="ex-page-copy">Every variant group the detector found. Pick the canonical spelling; merging creates review proposals, never direct file writes.</p></div>
      <div className="flex flex-wrap gap-2">
        <div className="ex-choice" role="group" aria-label="Consolidation field">
          {(["artist", "album"] as const).map((f) => <button key={f} aria-pressed={field === f} onClick={() => setField(f)} className="ex-choice">{f === "artist" ? "Artists" : "Albums"}</button>)}
        </div>
        <button className="rounded-lg border border-indigo-500/50 px-3 py-2 text-xs text-indigo-200 hover:bg-indigo-500/10 disabled:opacity-50" disabled={!authed || aiBusy} onClick={runAi}>{aiBusy ? "Asking AI…" : "AI assist (ambiguous names)"}</button>
      </div>
    </div>
    {err && <p role="alert" className="text-sm text-red-400">{err}</p>}
    {msg && <p role="status" className="text-sm text-emerald-300">{msg} <button className="underline" onClick={onReview}>Open review queue</button></p>}
    {data && <p className="text-xs text-neutral-500">{groups.length} open group{groups.length === 1 ? "" : "s"}{data.merge_status.total > 0 ? ` · ${data.merge_status.covered}/${data.merge_status.total} names already covered by merge decisions` : ""}</p>}
    {ai && ai.groups.length > 0 && <section className="rounded-2xl border border-amber-500/30 bg-neutral-900 p-5">
      <h3 className="font-medium">AI suggestions{ai.ai_provider ? ` (${ai.ai_provider})` : ""}</h3>
      <p className="mt-1 text-xs text-neutral-500">Proposed by the model from names the deterministic pass could not cluster. Review before merging.</p>
      <div className="mt-3 space-y-2">{ai.groups.map((g, i) => <div key={i} className="flex flex-wrap items-center gap-2 border-t border-neutral-800 py-2 text-sm">
        {g.variants.map((v) => <span key={v} className="rounded-lg bg-neutral-950 px-2 py-1 text-xs">{v}</span>)}
        {field === "artist" && <button className="ml-auto rounded-lg border border-indigo-500/50 px-2 py-1 text-xs text-indigo-200 hover:bg-indigo-500/10" disabled={!authed} onClick={async () => { setErr(null); try { const r = await api.mergeNames(field, g.variants[0] ?? g.suggested, g.variants.slice(1)); setMsg(`Merged into “${g.variants[0] ?? g.suggested}” — ${r.proposals_created} proposals created.`); await load(); } catch (e) { setErr(String(e)); } }}>Merge as proposed</button>}
      </div>)}</div>
    </section>}
    {data && data.merges.length > 0 && <section className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5">
      <h3 className="font-medium">Merge decisions</h3>
      <div className="mt-3 space-y-2">{data.merges.map((m) => <div key={m.id} className="flex flex-wrap items-center gap-2 border-t border-neutral-800 py-2 text-sm">
        <span className="font-medium">{m.canonical}</span><span className="text-xs text-neutral-500">← {m.variants.join(", ")}{m.artist_scope ? ` · ${m.artist_scope}` : ""}</span>
        <button className="ml-auto rounded-lg border border-neutral-700 px-2 py-1 text-xs hover:bg-neutral-800 disabled:opacity-50" disabled={!authed || busyKey !== null} onClick={() => undoMerge(m.id)}>Undo</button>
      </div>)}</div>
    </section>}
    <div className="space-y-3">{groups.map((group) => {
      const canon = chosen(group);
      const chosenVariants = selected[group.members_key] ?? new Set(group.variants.filter((v) => v.name !== canon).map((v) => v.name));
      return <article key={group.members_key} className="rounded-2xl border border-neutral-800 bg-neutral-900 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-medium">{group.artist_name ? `${group.artist_name} · ` : ""}{group.track_count} track{group.track_count === 1 ? "" : "s"} · {group.variants.length} variants</h3>
          <span className="text-xs text-neutral-500">suggested: {group.suggested}</span>
        </div>
        <div className="mt-3 space-y-1">{group.variants.map((v) => <label key={v.name} className="flex cursor-pointer items-center gap-3 rounded-lg bg-neutral-950 px-3 py-2 text-sm">
          <input type="radio" name={`canon-${group.members_key}`} checked={canon === v.name} onChange={() => pick(group, v.name)} />
          <input type="checkbox" checked={chosenVariants.has(v.name)} onChange={() => toggle(group, v.name)} disabled={canon === v.name} />
          <span className={canon === v.name ? "font-medium text-emerald-300" : ""}>{v.name}</span>
          <span className="ml-auto text-xs text-neutral-500">{v.count} track{v.count === 1 ? "" : "s"}</span>
        </label>)}</div>
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs hover:bg-indigo-500 disabled:opacity-50" disabled={!authed || busyKey !== null} onClick={() => merge(group)}>Merge into “{canon}”</button>
          <button className="rounded-lg border border-neutral-700 px-3 py-2 text-xs hover:bg-neutral-800 disabled:opacity-50" disabled={!authed || busyKey !== null} onClick={() => dismiss(group)}>Not the same — dismiss</button>
        </div>
      </article>;
    })}
    {data && groups.length === 0 && <div className="ex-card text-center text-sm text-neutral-400">No similar name groups found. Run a scan or re-analysis first.</div>}</div>
  </div>;
}

function AIProviders({ authed }: { authed: boolean }) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [discovered, setDiscovered] = useState<Discovered[] | null>(null);
  const [usage, setUsage] = useState<{ total_tokens: number; estimated_cost_cents: number } | null>(null);
  const [form, setForm] = useState({ name: "", base_url: "", api_key: "", model: "", is_cloud: false });
  const [err, setErr] = useState<string | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [savingModel, setSavingModel] = useState<number | null>(null);
  const load = () => { void api.providers().then(setProviders).catch((e) => setErr(String(e))); void api.aiUsage().then(setUsage).catch(() => {}); };
  const detect = async (localOnly = false) => { setDetecting(true); setErr(null); try { setDiscovered((await api.discover(localOnly)).providers); } catch (error) { setErr(String(error)); } finally { setDetecting(false); } };
  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  useEffect(() => { if (authed) void detect(true); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [authed]);
  const add = async (e: FormEvent) => { e.preventDefault(); setErr(null); try { await api.addProvider({ name: form.name, base_url: form.base_url, api_key: form.api_key || undefined, model: form.model || undefined, is_cloud: form.is_cloud }); setForm({ name: "", base_url: "", api_key: "", model: "", is_cloud: false }); load(); await detect(true); } catch (error) { setErr(String(error)); } };
  const choose = async (id: number, model: string) => { setSavingModel(id); setErr(null); try { const updated = await api.chooseProviderModel(id, model); setProviders((items) => items.map((item) => item.id === id ? updated : item)); setDiscovered((items) => items?.map((item) => item.id === id ? { ...item, recommended: model } : item) ?? null); } catch (error) { setErr(String(error)); } finally { setSavingModel(null); } };
  return <div className="grid gap-6 lg:grid-cols-2"><section><div className="mb-3 flex flex-wrap items-center gap-3"><div><p className="ex-kicker">Runtime</p><h1 className="ex-page-title">AI providers</h1></div><button className="rounded-lg border border-neutral-700 px-2 py-2 text-xs hover:bg-neutral-800 disabled:opacity-40" disabled={!authed || detecting} onClick={() => void detect()}>{detecting ? "Detecting…" : "Refresh models"}</button>{usage && <span className="text-xs text-neutral-500">{usage.total_tokens} tokens · {(usage.estimated_cost_cents / 100).toFixed(2)} USD</span>}</div>
    <p className="mb-3 text-xs text-neutral-400">Local models are detected on page open. Refresh also checks configured cloud providers. Recommended defaults use the current model, or the provider's first listed model; they are not quality tested.</p>
    <div className="space-y-2">{providers.map((provider) => { const found = discovered?.find((item) => item.id === provider.id); const selected = found?.models.includes(provider.model ?? "") ? provider.model : found?.recommended; return <div key={provider.id} className="rounded-xl border border-neutral-800 bg-neutral-900 p-4 text-sm"><div className="flex justify-between gap-3"><span className="font-medium">{provider.name}</span><span className={provider.is_cloud ? "text-amber-300" : "text-emerald-300"}>{provider.is_cloud ? "cloud" : "local"}</span></div><div className="mt-1 break-all font-mono text-xs text-neutral-400">{provider.base_url}</div><div className="mt-2 text-xs text-neutral-500">key: {provider.has_api_key ? "set" : "none"} · {found ? found.reachable ? `${found.models.length} models detected` : "Provider unreachable" : detecting ? "Checking models…" : "Not checked"}</div>
      {found?.reachable && found.models.length > 0 ? <><label className="mt-3 block text-xs text-neutral-300">Model<select className="ex-field mt-1 w-full px-3 py-2" value={selected ?? ""} disabled={savingModel !== null} onChange={(event) => void choose(provider.id, event.target.value)}>{found.models.map((model) => <option key={model} value={model}>{model}{model === found.recommended ? " · recommended" : ""}</option>)}</select></label>{selected && selected !== provider.model && <button className="ex-button ex-button--sm ex-button--secondary mt-2" disabled={savingModel !== null} onClick={() => void choose(provider.id, selected)}>Use recommended</button>}</> : <p className="mt-3 text-xs text-neutral-400">Current model: {provider.model ?? "None selected"}</p>}
      {found?.reachable && provider.model && !found.models.includes(provider.model) && <p className="mt-2 text-xs text-amber-300">Current model is no longer offered. Select an available model.</p>}
    </div>; })}{providers.length === 0 && <p className="text-sm text-neutral-500">No providers configured. Add a local or cloud endpoint to detect its models.</p>}</div>{err && <p role="alert" className="mt-3 text-xs text-red-400">{err}</p>}</section>
    <section><h2 className="mb-3 text-lg font-medium">Add OpenAI-compatible provider</h2><form className="space-y-3" onSubmit={add}><Field label="Name" value={form.name} onChange={(v) => setForm({ ...form, name: v })} /><Field label="Base URL (…/v1)" value={form.base_url} onChange={(v) => setForm({ ...form, base_url: v })} /><Field label="Model (optional)" value={form.model} onChange={(v) => setForm({ ...form, model: v })} /><Field label="API key (optional)" value={form.api_key} onChange={(v) => setForm({ ...form, api_key: v })} type="password" /><label className="flex items-center gap-2 text-sm text-neutral-300"><input type="checkbox" checked={form.is_cloud} onChange={(e) => setForm({ ...form, is_cloud: e.target.checked })} />Cloud provider (explicit authorization required)</label><button className="rounded-lg bg-indigo-600 px-3 py-2 text-sm hover:bg-indigo-500 disabled:opacity-40" disabled={!authed}>{authed ? "Add provider" : "Log in to add"}</button></form></section></div>;
}

function Field({ label, value, onChange, type = "text" }: { label: string; value: string; onChange: (v: string) => void; type?: string }) {
  const id = label.toLowerCase().replace(/[^a-z0-9]+/g, "-");
  return <label className="block"><span className="text-xs text-neutral-500">{label}</span><input id={id} type={type} className="mt-1 w-full rounded-lg border border-neutral-700 bg-neutral-800 px-3 py-2 text-sm focus:border-indigo-400 focus:outline-none" value={value} onChange={(e) => onChange(e.target.value)} /></label>;
}
