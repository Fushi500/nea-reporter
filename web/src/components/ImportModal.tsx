import { useEffect, useRef, useState } from "react";
import { Bluetooth, CheckCircle2, FileText, FolderUp, Loader2, Sparkles, UploadCloud, Wifi, X } from "lucide-react";
import {
  extractDroppedItems,
  triggerBleSync,
  triggerEzShareSync,
  triggerFixtures,
  uploadDroppedFiles,
  type DroppedFileItem,
} from "../api";
import type { UploadResponse } from "../types";

interface ImportModalProps {
  open: boolean;
  onClose: () => void;
  onImported: () => void;
}

export function ImportModal({ open, onClose, onImported }: ImportModalProps) {
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<UploadResponse | null>(null);
  const [ezUrl, setEzUrl] = useState("http://ezshare.card");

  const folderInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  async function processItems(items: DroppedFileItem[]) {
    if (!items.length) return;
    setBusy(true);
    setErrorMsg(null);
    setResult(null);
    setStatusMsg(`Uploading and parsing ${items.length} file(s)...`);
    try {
      const res = await uploadDroppedFiles(items);
      setResult(res);
      setStatusMsg(null);
      onImported();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Upload failed");
      setStatusMsg(null);
    } finally {
      setBusy(false);
    }
  }

  async function handleDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const items = await extractDroppedItems(e.dataTransfer);
    await processItems(items);
  }

  async function handleInputFiles(fileList: FileList | null) {
    if (!fileList || fileList.length === 0) return;
    const items: DroppedFileItem[] = Array.from(fileList).map((f) => ({
      file: f,
      relativePath: (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name,
    }));
    await processItems(items);
  }

  async function handleBleSync() {
    setBusy(true);
    setErrorMsg(null);
    setResult(null);
    setStatusMsg("Scanning for SEFAM Néa Auto over Bluetooth and reading stored 1-min sessions...");
    try {
      const res = await triggerBleSync({ maxSessions: 100 });
      setResult(res);
      setStatusMsg(null);
      onImported();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Bluetooth sync failed");
      setStatusMsg(null);
    } finally {
      setBusy(false);
    }
  }

  async function handleEzShare() {
    setBusy(true);
    setErrorMsg(null);
    setResult(null);
    setStatusMsg(`Connecting to ez Share Wi-Fi SD at ${ezUrl}...`);
    try {
      const res = await triggerEzShareSync(ezUrl);
      setResult(res);
      setStatusMsg(null);
      onImported();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "ez Share sync failed");
      setStatusMsg(null);
    } finally {
      setBusy(false);
    }
  }

  async function handleDemoFixtures() {
    setBusy(true);
    setErrorMsg(null);
    setResult(null);
    setStatusMsg("Generating & importing 14-night synthetic SEFAM Néa Auto SD dump...");
    try {
      const res = await triggerFixtures(14);
      setResult(res);
      setStatusMsg(null);
      onImported();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Fixture import failed");
      setStatusMsg(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="no-print fixed inset-0 z-50 flex items-center justify-center bg-[#1d1d1f]/40 p-4 backdrop-blur-xs"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-modal-title"
        className="w-full max-w-[580px] overflow-hidden rounded-[18px] border border-[var(--border)] bg-white shadow-[var(--elev-raised)]"
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-4 border-b border-[var(--border-soft)] px-6 py-5">
          <div>
            <h2 id="import-modal-title" className="text-[18px] font-semibold leading-tight text-[var(--fg)]">
              Import CPAP Therapy Data
            </h2>
            <p className="mt-0.5 text-xs text-[var(--muted)]">
              Sync via Bluetooth, drop a SEFAM Néa SD card folder, or load an Access Lite report
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close import dialog"
            className="inline-flex h-8 w-8 items-center justify-center rounded-full border border-[var(--border-soft)] bg-[var(--surface)] text-[var(--fg-2)] transition hover:border-[var(--border)] hover:bg-white hover:text-[var(--fg)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex flex-col gap-4 px-6 py-5">
          {/* Direct Bluetooth Sync Banner */}
          <div className="flex flex-col gap-3 rounded-xl border border-[var(--border-soft)] bg-[var(--surface-warm)] p-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="flex items-center gap-1.5 text-[13.5px] font-semibold text-[var(--fg)]">
                <Bluetooth className="h-4 w-4 text-[var(--accent)]" />
                Direct SEFAM Néa Bluetooth Sync (Read-Only)
              </div>
              <p className="mt-0.5 text-xs leading-relaxed text-[var(--muted)]">
                Pulls all stored nights at 1-minute resolution (Pressure, Leak, OA/CA/OH/CH &amp; Settings) directly
                without an SD card. Wake the Néa screen first.
              </p>
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={handleBleSync}
              className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)] disabled:opacity-55"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Bluetooth className="h-3.5 w-3.5" />}
              Sync Bluetooth
            </button>
          </div>

          {/* Drag & Drop Target */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
            className={`flex flex-col items-center justify-center rounded-xl border-[1.5px] border-dashed px-6 py-7 text-center transition ${
              dragging
                ? "border-[var(--accent)] bg-[#0071e3]/[0.05]"
                : "border-[var(--border)] bg-[var(--surface-warm)] hover:border-[var(--accent)]"
            }`}
          >
            {busy ? (
              <Loader2 className="mb-2.5 h-8 w-8 animate-spin text-[var(--accent)]" />
            ) : (
              <UploadCloud className="mb-2.5 h-8 w-8 text-[var(--accent)]" />
            )}
            <p className="text-sm font-semibold text-[var(--fg)]">
              {statusMsg || "Drop SEFAM SD card folder or Access Lite report here"}
            </p>
            <p className="mt-1 text-xs text-[var(--muted)]">
              Raw binary waveforms (<span className="mono">.FLW, .PRE, .LK, .LOG, .INI</span>) are archived locally
              into <span className="mono">./data/raw/</span>
            </p>

            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => folderInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-full bg-[var(--fg)] px-4 py-2 text-xs font-medium text-white transition hover:bg-[#333336] disabled:opacity-55"
              >
                <FolderUp className="h-3.5 w-3.5" />
                Select SD Card Folder
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-white px-4 py-2 text-xs font-medium text-[var(--fg)] transition hover:bg-[var(--surface)] disabled:opacity-55"
              >
                <FileText className="h-3.5 w-3.5" />
                Select PDF / CSV / ZIP
              </button>
            </div>

            <input
              ref={folderInputRef}
              type="file"
              multiple
              webkitdirectory=""
              className="hidden"
              onChange={(e) => handleInputFiles(e.target.files)}
            />
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".pdf,.csv,.txt,.zip,.json,.INI,.FLW,.PRE,.LK,.LOG,.DET"
              className="hidden"
              onChange={(e) => handleInputFiles(e.target.files)}
            />
          </div>

          {/* ez Share Wi-Fi SD & Synthetic Demo Fixtures */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="rounded-xl border border-[var(--border-soft)] bg-white p-3.5">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-[var(--fg)]">
                <Wifi className="h-3.5 w-3.5 text-[var(--accent)]" />
                ez Share Wi-Fi SD Sync
              </div>
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={ezUrl}
                  onChange={(e) => setEzUrl(e.target.value)}
                  className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-warm)] px-2.5 py-1.5 text-xs text-[var(--fg)] focus:border-[var(--accent)] focus:bg-white focus:outline-none"
                  placeholder="http://ezshare.card"
                />
                <button
                  type="button"
                  disabled={busy}
                  onClick={handleEzShare}
                  className="shrink-0 rounded-lg bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-white transition hover:bg-[var(--accent-hover)] disabled:opacity-55"
                >
                  Sync
                </button>
              </div>
            </div>

            <div className="flex flex-col justify-between rounded-xl border border-[var(--border-soft)] bg-white p-3.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--fg)]">
                <Sparkles className="h-3.5 w-3.5 text-amber-500" />
                Synthetic Néa Auto Fixture
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={handleDemoFixtures}
                className="mt-2 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-warm)] px-3 py-1.5 text-xs font-medium text-[var(--fg)] transition hover:bg-[var(--surface)] disabled:opacity-55"
              >
                Generate &amp; Import 14 Demo Nights
              </button>
            </div>
          </div>

          {errorMsg && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-[var(--tone-bad-ink)]">
              {errorMsg}
            </div>
          )}

          {result && (
            <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 px-3.5 py-2.5 text-xs text-[var(--tone-ok-ink)] num">
              <div className="flex items-center gap-1.5 font-semibold">
                <CheckCircle2 className="h-4 w-4 text-[var(--success)]" />
                Import Complete ({result.kind})
              </div>
              <p className="mt-0.5">
                Added {result.sessions_added}, updated {result.sessions_updated}, skipped {result.sessions_skipped}{" "}
                duplicate session(s).
              </p>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-[var(--border-soft)] bg-[var(--surface-warm)] px-6 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-full border border-[var(--border)] bg-white px-4 py-1.5 text-xs font-medium text-[var(--fg)] transition hover:bg-[var(--surface)]"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
