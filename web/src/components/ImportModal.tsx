import { useEffect, useRef, useState } from "react";
import {
  AlertCircle, Bluetooth, CheckCircle2, ChevronDown, FileUp, FolderOpen, HardDrive, LoaderCircle, LockKeyhole, Upload, Wifi,
} from "lucide-react";
import {
  extractDroppedItems, triggerBleSync, triggerEzShareSync, uploadDroppedFiles, type DroppedFileItem,
} from "../api";
import type { UploadResponse } from "../types";
import { rangeLabel } from "../therapy";
import { Dialog } from "./Dialog";

interface ImportProps {
  open: boolean;
  onClose: () => void;
  onOpen: () => void;
  onImported: () => void;
  demo: boolean;
}

type Status =
  | { kind: "busy"; message: string }
  | { kind: "error"; message: string }
  | { kind: "complete"; result: UploadResponse };

export function ImportModal({ open, onClose, onOpen, onImported, demo }: ImportProps) {
  const [status, setStatus] = useState<Status | null>(null);
  const [dragging, setDragging] = useState(false);
  const [ezUrl, setEzUrl] = useState("http://ezshare.card");
  const [fullSync, setFullSync] = useState(false);
  const [address, setAddress] = useState("");
  const busy = status?.kind === "busy";
  const busyRef = useRef(false);
  const completed = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const statusRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open && status) statusRef.current?.scrollIntoView({ block: "nearest" });
  }, [open, status]);

  function close() {
    // The user can add several files before closing. A later error must not
    // prevent the dashboard from picking up an earlier successful import.
    if (completed.current) {
      onImported();
      completed.current = false;
    }
    onClose();
    if (!busy) setStatus(null);
  }

  async function run(message: string, operation: () => Promise<UploadResponse>) {
    if (busyRef.current) return;
    busyRef.current = true;
    onOpen();
    setStatus({ kind: "busy", message });
    try {
      const result = await operation();
      if (result.sessions_added || result.sessions_updated || result.sessions_skipped) completed.current = true;
      setStatus({ kind: "complete", result });
    } catch (error) {
      setStatus({ kind: "error", message: error instanceof Error ? error.message : "Could not import data." });
    } finally {
      busyRef.current = false;
    }
  }

  function upload(items: DroppedFileItem[]) {
    if (!items.length) throw new Error("No files found. Use Choose folder to import an SD card.");
    return uploadDroppedFiles(items);
  }

  function pick(input: HTMLInputElement) {
    const items = Array.from(input.files ?? []).map((file) => ({ file, relativePath: file.webkitRelativePath || file.name }));
    input.value = "";
    if (items.length) void run("Reading files and updating nights…", () => upload(items));
  }

  function sync() {
    void run("Looking for your Néa Auto and reading stored nights…", () => triggerBleSync({
      address: address.trim(), fullResync: fullSync, maxSessions: 500,
    }));
  }

  // Use one listener for both the page and the dialog. A drop must run exactly once.
  useEffect(() => {
    let depth = 0;
    const enter = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      depth++;
      setDragging(true);
    };
    const over = (event: DragEvent) => {
      if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
    };
    const leave = () => {
      depth = Math.max(0, depth - 1);
      if (!depth) setDragging(false);
    };
    const drop = (event: DragEvent) => {
      const transfer = event.dataTransfer;
      if (!transfer?.types.includes("Files")) return;
      event.preventDefault();
      depth = 0;
      setDragging(false);
      if (busyRef.current || (document.querySelector("dialog[open]") && !open)) return;
      void run("Reading dropped files…", async () => upload(await extractDroppedItems(transfer)));
    };
    window.addEventListener("dragenter", enter);
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter);
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  });

  const result = status?.kind === "complete" ? status.result : null;
  const dates = result?.sleep_dates;
  return (
    <>
      <div className="header-actions">
        <button className="btn" onClick={onOpen}><Upload />Import</button>
        <button className="btn primary" disabled={busy} onClick={sync} aria-label="Sync Bluetooth">
          {busy ? <LoaderCircle className="spin" /> : <Bluetooth />}
          <span>{busy ? "Importing…" : <>Sync<span className="long-label"> Bluetooth</span></>}</span>
        </button>
      </div>
      {dragging && !open && !busy && <div className="drop-overlay"><FolderOpen />Drop your SD folder or report here</div>}
      {!open && status && !busy && (
        <button className="toast" onClick={onOpen}>{result ? "Import finished" : "Import failed"} · View details</button>
      )}
      {open && (
        <Dialog title="Import data" onClose={close}>
          <div className="sheet-body">
            <p className="helper privacy"><LockKeyhole />{demo ? "A successful import replaces the sample view. Your data stays on this device." : "Your therapy data stays on this device."}</p>
            {status && (
              <div ref={statusRef}>
                {status.kind === "busy" && <div className="message" role="status"><LoaderCircle className="spin" />{status.message}</div>}
                {status.kind === "error" && <div className="message error" role="alert"><AlertCircle />{status.message}</div>}
                {result && (
                  <div className="import-result" role="status">
                    <div className="inline-title"><CheckCircle2 />{result.sessions_added || result.sessions_updated ? "Import complete" : "No new records"}</div>
                    {dates?.length ? <p>{rangeLabel(dates[0], dates[dates.length - 1])}</p> : null}
                    <p>{result.sessions_added} added · {result.sessions_updated} updated · {result.sessions_skipped} unchanged</p>
                    {result.warnings?.length ? (
                      <details open><summary>Import warnings ({result.warnings.length})</summary>
                        {result.warnings.map((w, index) => <p key={index}>{w}</p>)}
                      </details>
                    ) : null}
                    <button className="btn primary" onClick={close}>View overview</button>
                  </div>
                )}
              </div>
            )}
            <fieldset disabled={busy} className="import-inputs">
              <div className={`drop-area${dragging ? " is-over" : ""}`}>
                <HardDrive size={24} />
                <h3>Drop an SD folder or report here</h3>
                <p className="helper">Néa card files, ZIP, Access Lite PDF, CSV, TXT or an archived Bluetooth JSON file</p>
                <div className="button-row">
                  <button className="btn primary" onClick={() => folderInput.current?.click()}><FolderOpen />Choose folder</button>
                  <button className="btn" onClick={() => fileInput.current?.click()}><FileUp />Choose files</button>
                </div>
                <input ref={folderInput} aria-label="SD folder" type="file" multiple webkitdirectory="" hidden onChange={(e) => pick(e.currentTarget)} />
                <input ref={fileInput} aria-label="Report or archive files" type="file" multiple hidden onChange={(e) => pick(e.currentTarget)} />
              </div>
              <div className="import-source">
                <div className="inline-title"><Bluetooth />Bluetooth</div>
                <p className="helper">Wake the Néa Auto and enable Bluetooth. Sync reads stored data at one-minute intervals. It cannot change settings.</p>
                <details>
                  <summary>Sync options</summary>
                  <label>Device address or macOS UUID (optional)
                    <input type="text" value={address} onChange={(e) => setAddress(e.target.value)} placeholder="Find automatically" />
                  </label>
                  <label className="check"><input type="checkbox" checked={fullSync} onChange={(e) => setFullSync(e.target.checked)} />Re-read older sessions (up to 500)</label>
                </details>
                <button className="btn" onClick={sync}>Sync Bluetooth</button>
              </div>
              <details className="import-source">
                <summary><Wifi />ez Share Wi-Fi card<ChevronDown /></summary>
                <form onSubmit={(event) => {
                  event.preventDefault();
                  void run("Connecting to your Wi-Fi SD card…", () => triggerEzShareSync(ezUrl.trim()));
                }}>
                  <label>Card address<input value={ezUrl} type="url" required pattern="https?://.+" onChange={(e) => setEzUrl(e.target.value)} /></label>
                  <button className="btn" type="submit">Sync card</button>
                </form>
              </details>
            </fieldset>
          </div>
        </Dialog>
      )}
    </>
  );
}
