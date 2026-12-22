import { useEffect, useState } from "react";
import { api, type BrowserPage, type LinkedFolder } from "./api";

export function FolderLinks({ authed, isAdmin, onOpenBrowser }: { authed: boolean; isAdmin: boolean; onOpenBrowser: () => void }) {
  const [folders, setFolders] = useState<LinkedFolder[]>([]);
  const [page, setPage] = useState<BrowserPage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!authed) { setFolders([]); setPage(null); return; }
    void Promise.all([api.linkedFolders(), api.browse("")]).then(([links, root]) => { setFolders(links.items); setPage(root); }).catch((cause) => setError(String(cause)));
  }, [authed]);
  const browse = async (path: string) => { setError(null); try { setPage(await api.browse(path)); } catch (cause) { setError(String(cause)); } };
  const add = async () => {
    if (!page?.path) return;
    setBusy(true); setError(null);
    try { setFolders((await api.addLinkedFolder(page.path)).items); } catch (cause) { setError(String(cause)); } finally { setBusy(false); }
  };
  const remove = async (path: string) => {
    setBusy(true); setError(null);
    try { setFolders((await api.removeLinkedFolder(path)).items); } catch (cause) { setError(String(cause)); } finally { setBusy(false); }
  };
  return <section className="ex-card space-y-4"><div><h2 className="text-lg font-semibold">Linked music folders</h2><p className="mt-1 text-sm text-neutral-400">Choose a folder the server can see. Linked folders appear as Browser shortcuts. A library scan indexes mounted folders, including linked drives.</p></div>
    <div className="space-y-2">{folders.map((folder) => <div key={folder.path} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-neutral-700 px-3 py-2 text-sm"><span className="break-all">{folder.path} <span className={folder.available ? "text-green-400" : "text-yellow-400"}>({folder.available ? "folder visible" : "folder unavailable"})</span></span><div className="flex gap-2"><button className="ex-button ex-button--sm ex-button--secondary" disabled={!folder.available} onClick={onOpenBrowser}>Open Browser</button>{isAdmin && <button className="ex-button ex-button--sm ex-button--secondary" disabled={busy} onClick={() => void remove(folder.path)}>Unlink</button>}</div></div>)}{folders.length === 0 && <p className="text-sm text-neutral-400">No folder shortcuts yet. The main music folder remains available.</p>}</div>
    {isAdmin && page && <div className="space-y-3"><h3 className="text-sm font-semibold">Add folder</h3><div className="flex flex-wrap items-center gap-2 text-sm"><button className="ex-button ex-button--sm ex-button--secondary" onClick={() => void browse("")}>Music root</button>{page.path && <button className="ex-button ex-button--sm ex-button--secondary" onClick={() => void browse(page.path.split("/").slice(0, -1).join("/"))}>Up</button>}<span className="break-all text-neutral-400">/{page.path}</span></div><div className="max-h-48 space-y-1 overflow-y-auto">{page.entries.filter((entry) => entry.kind === "folder").map((entry) => <button key={entry.path} className="block w-full rounded px-2 py-1 text-left text-sm hover:bg-neutral-800" onClick={() => void browse(entry.path)}>▸ {entry.name}</button>)}</div><button className="ex-button ex-button--sm" disabled={!page.path || busy || folders.some((item) => item.path === page.path)} onClick={() => void add()}>{busy ? "Saving…" : "Link this folder"}</button></div>}
    <p className="text-xs text-neutral-400">For another host drive, an administrator must first create an empty target folder in the main music folder, then bind mount the drive there for both API and writer containers. See Documentation and README. Linking or unlinking a shortcut never changes files or Docker mounts.</p>
    {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
  </section>;
}
