import { useRef, useState } from "react";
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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs no-print">
      <div className="w-full max-w-xl rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Import SEFAM Néa Auto Data</h2>
            <p className="text-xs text-slate-500">
              Sync directly via Bluetooth (no SD card needed), or drop an SD folder / Access Lite report
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Direct SEFAM Néa Bluetooth Sync (Read-Only) */}
        <div className="mb-4 flex flex-col gap-3 rounded-xl border border-violet-200 bg-violet-50/70 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div className="flex items-center gap-1.5 text-sm font-semibold text-violet-950">
              <Bluetooth className="h-4 w-4 text-violet-600" />
              Direct SEFAM Néa Bluetooth Sync (Read-Only)
            </div>
            <p className="mt-0.5 text-xs text-violet-800/90">
              Pulls all stored nights at 1-minute resolution (Pressure, Leak, OA/CA/OH/CH, Snore &amp; Settings) directly
              from the CPAP without an SD card. Wake the Néa screen first.
            </p>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={handleBleSync}
            className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-violet-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-violet-700 disabled:opacity-50"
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
          className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-8 text-center transition ${
            dragging ? "border-sky-500 bg-sky-50" : "border-slate-300 bg-slate-50/70"
          }`}
        >
          {busy ? (
            <Loader2 className="mb-3 h-10 w-10 animate-spin text-sky-600" />
          ) : (
            <UploadCloud className="mb-3 h-10 w-10 text-sky-600" />
          )}
          <p className="text-sm font-medium text-slate-800">
            {statusMsg || "Drag & drop SD card folder or Sefam Access Lite report here"}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Raw binary waveforms (`.FLW`, `.PRE`, `.LK`, `.LOG`, `.INI`) are archived locally into `./data/raw/`
          </p>

          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => folderInputRef.current?.click()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              <FolderUp className="h-3.5 w-3.5" />
              Select SD Card Folder
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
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

        {/* ez Share Wi-Fi SD & Synthetic Demo row */}
        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-slate-200 p-3">
            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-slate-800">
              <Wifi className="h-3.5 w-3.5 text-sky-600" />
              ez Share Wi-Fi SD Sync
            </div>
            <div className="flex gap-1.5">
              <input
                type="text"
                value={ezUrl}
                onChange={(e) => setEzUrl(e.target.value)}
                className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-700"
                placeholder="http://ezshare.card"
              />
              <button
                type="button"
                disabled={busy}
                onClick={handleEzShare}
                className="shrink-0 rounded-md bg-sky-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                Sync
              </button>
            </div>
          </div>

          <div className="flex flex-col justify-between rounded-xl border border-slate-200 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800">
              <Sparkles className="h-3.5 w-3.5 text-amber-500" />
              Synthetic Néa Auto Fixture
            </div>
            <button
              type="button"
              disabled={busy}
              onClick={handleDemoFixtures}
              className="mt-1.5 w-full rounded-md border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
            >
              Generate &amp; Import 14 Demo Nights
            </button>
          </div>
        </div>

        {errorMsg && (
          <div className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {errorMsg}
          </div>
        )}

        {result && (
          <div className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs text-emerald-900">
            <div className="flex items-center gap-1.5 font-semibold">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              Import Complete ({result.kind})
            </div>
            <p className="mt-0.5 text-emerald-800">
              Added {result.sessions_added}, updated {result.sessions_updated}, skipped {result.sessions_skipped} duplicate
              session(s).
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
