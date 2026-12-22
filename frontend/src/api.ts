// Tiny fetch wrapper. ponytail: plain fetch + localStorage token; adopt TanStack
// Query when cross-view caching/refetch actually hurts (plan lists it for later).

const TOKEN_KEY = "mi_token";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t: string | null) =>
  t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY);

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init.headers,
    },
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

async function uploadReq<T>(path: string, form: FormData): Promise<T> {
  const token = getToken();
  const res = await fetch(path, {
    method: "POST",
    body: form, // no Content-Type: the browser sets the multipart boundary
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export const api = {
  status: () => req<SystemStatus>("/api/v1/system/status"),
  statistics: () => req<Statistics>("/api/v1/library/statistics"),
  tracks: (q = "", offset = 0, names: "all" | "suspect" = "all", letter: string | null = null) => {
    const params = new URLSearchParams({ limit: "100", offset: String(offset), names });
    if (q) params.set("q", q);
    if (letter) params.set("letter", letter);
    return req<TrackPage>(`/api/v1/tracks?${params}`);
  },
  track: (id: number) => req<Track>(`/api/v1/tracks/${id}`),
  renameTrack: (id: number, filename: string) => req<Track>(`/api/v1/tracks/${id}/filename`, { method: "PATCH", body: JSON.stringify({ filename }) }),
  audioBlob: async (id: number, signal: AbortSignal) => {
    const token = getToken();
    const response = await fetch(`/api/v1/tracks/${id}/audio`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {}, signal,
    });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return response.blob();
  },
  analyse: (id: number) => req<Analysis>(`/api/v1/tracks/${id}/analyse`, { method: "POST" }),
  startBatch: (autoApply: boolean, scope: ReviewScope) => req<BatchRun>("/api/v1/analyses", { method: "POST", body: JSON.stringify({ auto_apply: autoApply, scope }) }),
  scanEligibility: () => req<ScanEligibility>("/api/v1/analyses/eligibility"),
  batch: (id: number) => req<BatchRun>(`/api/v1/analyses/${id}`),
  latestBatch: () => req<BatchRun | null>("/api/v1/analyses/latest"),
  proposals: (id: number) => req<Proposal[]>(`/api/v1/tracks/${id}/proposals`),
  changes: (status?: string) => req<Proposal[]>(`/api/v1/changes${status ? `?status=${status}` : ""}`),
  approve: (id: number) => req<Proposal>(`/api/v1/changes/${id}/approve`, { method: "POST" }),
  reject: (id: number) => req<Proposal>(`/api/v1/changes/${id}/reject`, { method: "POST" }),
  editChange: (id: number, values: { title: string; artist: string | null; album: string | null }) =>
    req<Proposal>(`/api/v1/changes/${id}`, { method: "PATCH", body: JSON.stringify(values) }),
  manualChange: (trackId: number, values: { title: string; artist: string | null; album: string | null }) =>
    req<Proposal>(`/api/v1/changes/manual/${trackId}`, { method: "POST", body: JSON.stringify(values) }),
  approveAll: (ids: number[]) => req<{ updated: number }>("/api/v1/changes/approve-all", { method: "POST", body: JSON.stringify({ ids }) }),
  rejectAll: (ids: number[]) => req<{ updated: number }>("/api/v1/changes/reject-all", { method: "POST", body: JSON.stringify({ ids }) }),
  apply: (id: number) => req<Proposal>(`/api/v1/changes/${id}/apply`, { method: "POST" }),
  applyApproved: (ids: number[]) => req<ApplyRun>("/api/v1/changes/apply-approved", { method: "POST", body: JSON.stringify({ ids }) }),
  latestApplyRun: () => req<ApplyRun | null>("/api/v1/changes/apply-runs/latest"),
  applyRun: (id: number) => req<ApplyRun>(`/api/v1/changes/apply-runs/${id}`),
  rollback: (id: number) => req<Proposal>(`/api/v1/changes/${id}/rollback`, { method: "POST" }),
  login: (username: string, password: string) =>
    req<{ token: string }>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  me: () => req<{ id: number; username: string; role: string }>("/api/v1/auth/me"),
  startScan: () => req<Scan>("/api/v1/scans", { method: "POST" }),
  scan: (id: number) => req<Scan>(`/api/v1/scans/${id}`),
  startAudioScan: () => req<AudioRun>("/api/v1/audio/scans", { method: "POST" }),
  latestAudioScan: () => req<AudioRun | null>("/api/v1/audio/scans/latest"),
  audioDuplicates: () => req<{ count: number; groups: AudioDuplicateGroup[] }>("/api/v1/audio/duplicates"),
  exactDuplicates: () => req<{ count: number; groups: ExactDuplicateGroup[] }>("/api/v1/duplicates"),
  browse: (path = "") => req<BrowserPage>(`/api/v1/browser?path=${encodeURIComponent(path)}`),
  linkedFolders: () => req<{ items: LinkedFolder[] }>("/api/v1/library/folders"),
  addLinkedFolder: (path: string) => req<{ items: LinkedFolder[] }>("/api/v1/library/folders", { method: "POST", body: JSON.stringify({ path }) }),
  removeLinkedFolder: (path: string) => req<{ items: LinkedFolder[] }>("/api/v1/library/folders", { method: "DELETE", body: JSON.stringify({ path }) }),
  browserImageBlob: async (path: string, signal: AbortSignal) => {
    const token = getToken();
    const response = await fetch(`/api/v1/browser/image?path=${encodeURIComponent(path)}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {}, signal,
    });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return response.blob();
  },
  quarantineSettings: () => req<QuarantineSettings>("/api/v1/quarantine/settings"),
  updateQuarantineSettings: (value: QuarantineSettings) => req<QuarantineSettings>("/api/v1/quarantine/settings", { method: "PUT", body: JSON.stringify(value) }),
  quarantine: () => req<{ items: QuarantineItem[] }>("/api/v1/quarantine"),
  quarantineTrack: (trackId: number, reason: "duplicate" | "manual", keepTrackId?: number) => req<{ key: string }>(`/api/v1/quarantine/tracks/${trackId}`, { method: "POST", body: JSON.stringify({ reason, keep_track_id: keepTrackId }) }),
  suggestDuplicateKeeper: (checksum: string) => req<{ keep_track_id: number; reason: string; provider: string }>(`/api/v1/quarantine/duplicates/${checksum}/suggestion`, { method: "POST" }),
  restoreTrack: (key: string) => req<{ status: string }>(`/api/v1/quarantine/${key}/restore`, { method: "POST" }),
  retryQuarantine: (key: string) => req<{ status: string }>(`/api/v1/quarantine/${key}/retry`, { method: "POST" }),
  automation: () => req<AutomationSchedule>("/api/v1/automation"),
  updateAutomation: (hours: number) => req<AutomationSchedule>("/api/v1/automation", { method: "PUT", body: JSON.stringify({ scan_interval_hours: hours }) }),

  consolidation: (field: "artist" | "album") => req<ConsolidationResult>(`/api/v1/consolidation/${field}s`),
  mergeNames: (field: "artist" | "album", canonical: string, variants: string[], artistScope?: string) =>
    req<MergeResult>(`/api/v1/consolidation/${field}/merge`, { method: "POST", body: JSON.stringify({ canonical, variants, artist_scope: artistScope }) }),
  removeMerge: (field: "artist" | "album", id: number) =>
    req<void>(`/api/v1/consolidation/${field}/merges/${id}`, { method: "DELETE" }),
  dismissGroup: (field: "artist" | "album", membersKey: string) =>
    req<{ dismissed: string }>(`/api/v1/consolidation/${field}/dismiss`, { method: "POST", body: JSON.stringify({ members_key: membersKey }) }),
  aiSuggestions: (field: "artist" | "album") =>
    req<AiSuggestions>(`/api/v1/consolidation/${field}/ai-suggestions`),
  artwork: (trackId: number) => req<ArtworkStatus>(`/api/v1/tracks/${trackId}/artwork/status`),
  artworkImage: async (trackId: number, signal?: AbortSignal) => {
    const token = getToken();
    const response = await fetch(`/api/v1/tracks/${trackId}/artwork`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {}, signal,
    });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    return response.blob();
  },
  coverCandidates: (trackId: number) => req<{ candidates: CoverCandidate[] }>(`/api/v1/tracks/${trackId}/artwork/covers`),
  fetchCover: (trackId: number, frontUrl: string) =>
    req<ArtworkStatus & { embedded_in_file: boolean }>(`/api/v1/tracks/${trackId}/artwork/fetch?front_url=${encodeURIComponent(frontUrl)}`, { method: "POST" }),
  uploadCover: (trackId: number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return uploadReq<ArtworkStatus & { embedded_in_file: boolean }>(`/api/v1/tracks/${trackId}/artwork/upload`, form);
  },
  removeCover: (trackId: number) => req<void>(`/api/v1/tracks/${trackId}/artwork`, { method: "DELETE" }),
  rollbackCover: (trackId: number) => req<ArtworkStatus>(`/api/v1/tracks/${trackId}/artwork/rollback`, { method: "POST" }),

  providers: () => req<Provider[]>("/api/v1/ai/providers"),
  addProvider: (p: ProviderIn) =>
    req<Provider>("/api/v1/ai/providers", { method: "POST", body: JSON.stringify(p) }),
  discover: (localOnly = false) => req<{ providers: Discovered[] }>(`/api/v1/ai/providers/discover${localOnly ? "?local_only=true" : ""}`, { method: "POST" }),
  chooseProviderModel: (id: number, model: string) => req<Provider>(`/api/v1/ai/providers/${id}/model`, { method: "PUT", body: JSON.stringify({ model }) }),
  aiUsage: () => req<AIUsage>("/api/v1/ai/usage"),
};

export type Provider = {
  id: number;
  name: string;
  kind: string;
  base_url: string;
  model: string | null;
  is_cloud: boolean;
  enabled: boolean;
  has_api_key: boolean;
};

export type ProviderIn = {
  name: string;
  base_url: string;
  api_key?: string;
  model?: string;
  is_cloud?: boolean;
};

export type Discovered = { id: number; name: string; reachable: boolean; models: string[]; recommended?: string | null };
export type AIUsage = { total_tokens: number; estimated_cost_cents: number };

export type SystemStatus = {
  name: string;
  version: string;
  status: string;
  checks: { name: string; status: "ok" | "warning" | "error"; detail: string }[];
  ai_mode: string;
  ai_cloud_enabled: boolean;
  metadata_write_enabled: boolean;
  music_library_configured: boolean;
};

export type Statistics = {
  total_tracks: number;
  total_artists: number;
  total_albums: number;
  total_duration_seconds: number;
  total_size_bytes: number;
  missing_metadata: number;
  missing_artwork: number;
};

export type Track = {
  id: number;
  relative_path: string;
  filename: string;
  extension: string;
  size: number;
  title: string | null;
  artist: string | null;
  album: string | null;
  album_artist: string | null;
  genre: string | null;
  track_number: number | null;
  year: number | null;
  duration: number | null;
  codec: string | null;
  bitrate: number | null;
  sample_rate: number | null;
  channels: number | null;
  has_artwork: boolean;
  issues: string[];
};

export type TrackPage = { total: number; items: Track[]; letters: string[] };

export type Scan = {
  id: number;
  status: string;
  files_seen: number;
  files_new: number;
  files_updated: number;
  files_skipped: number;
  errors: number;
  message: string | null;
};

export type AudioRun = { id: number; status: string; total: number; processed: number; skipped: number; failed: number };
export type AudioDuplicateGroup = { type: "audio"; count: number; tracks: { id: number; relative_path: string; title: string | null; artist: string | null; duration: number | null }[] };
export type ExactDuplicateGroup = { type: "exact"; checksum: string; count: number; tracks: { id: number; relative_path: string; size: number; duration: number | null; bitrate: number | null; has_artwork: boolean }[] };
export type BrowserPage = { path: string; entries: { name: string; path: string; kind: "folder" | "file" | "image"; track_id: number | null }[] };
export type LinkedFolder = { path: string; available: boolean };
export type QuarantineSettings = { song_deletion_enabled: boolean; ai_duplicate_suggestions_enabled: boolean };
export type QuarantineItem = { key: string; track_id: number; relative_path: string; reason: string; status: string };
export type AutomationSchedule = { scan_interval_hours: number; next_scan_at: string | null };

export type BatchRun = { id: number; status: string; auto_apply: boolean; total: number; processed: number; proposed: number; applied: number; errors: number; message: string | null };

export type ReviewScope = "not_approved" | "new" | "never_changed" | "previously_approved" | "all" | "force_all";
export type ScanEligibility = Record<ReviewScope, number>;
export type ReviewFlags = { new_file: boolean; not_approved: boolean; never_changed: boolean; previously_approved: boolean };

export type ApplyRun = { id: number; status: string; total: number; processed: number; applied: number; skipped: number; failed: number; message: string | null };

export type Candidate = {
  source: string;
  title: string | null;
  artist: string | null;
  album: string | null;
  year: number | null;
  duration: number | null;
  confidence: number;
  band: string;
  evidence: { field: string; similarity: number; detail: string }[];
};

export type Analysis = {
  track_id: number;
  ai_provider: string | null;
  ai_error: string | null;
  resolved: boolean;
  query: { artist: string | null; title: string | null; album: string | null; duration: number | null; free_text: string | null };
  best: Candidate | null;
  candidates: Candidate[];
  proposal: Proposal | null;
};

export type NameVariant = { name: string; count: number };

export type NameGroup = {
  field: "artist" | "album";
  artist_name?: string;
  members_key: string;
  track_count: number;
  suggested: string;
  variants: NameVariant[];
};

export type MergeDecisionRow = { id: number; canonical: string; variants: string[]; artist_scope: string | null; created_at: string };

export type ConsolidationResult = {
  groups: NameGroup[];
  merges: MergeDecisionRow[];
  merge_status: { total: number; covered: number };
};

export type MergeResult = {
  id: number;
  field: string;
  canonical: string;
  variants: string[];
  proposals_created: number;
};

export type AiSuggestionGroup = { variants: string[]; suggested: string; similar_to_existing: boolean };

export type AiSuggestions = {
  field: string;
  ai_provider?: string;
  note?: string;
  groups: AiSuggestionGroup[];
};

export type ArtworkStatus = { has_artwork: boolean; source: string | null; mime_type: string | null; can_rollback: boolean };

export type CoverCandidate = {
  release_group_id: string;
  title: string | null;
  artist: string | null;
  thumb_url: string | null;
  front_url: string;
};

export type Proposal = {
  id: number;
  track_id: number;
  status: string;
  source: string;
  confidence: number;
  proposed: Record<string, string | number | null>;
  evidence: { field: string; similarity: number; detail: string }[];
  error: string | null;
  review?: ReviewFlags;
  created_at: string;
  applied_at: string | null;
  track: Pick<Track, "filename" | "title" | "artist" | "album" | "relative_path">;
};
