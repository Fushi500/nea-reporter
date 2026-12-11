import type {
  ReportPayload,
  SessionDetailResponse,
  SessionRecord,
  UploadResponse,
  WaveformResponse,
} from "./types";

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (typeof body.detail === "string") msg = body.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export interface DateRange {
  start?: string;
  end?: string;
  days?: number;
}

function readApi(demo: boolean) {
  return demo ? "/api/demo" : "/api";
}

export function fetchReport(range: DateRange, demo: boolean, signal: AbortSignal) {
  const params = new URLSearchParams();
  if (range.start) params.set("start", range.start);
  if (range.end) params.set("end", range.end);
  if (range.days) params.set("days", String(range.days));
  return fetchJson<ReportPayload>(`${readApi(demo)}/report?${params}`, { signal });
}

export async function fetchSessions(start: string, end: string, demo: boolean, signal: AbortSignal) {
  const params = new URLSearchParams({ start, end, limit: "500", primary_only: "true" });
  const result: SessionRecord[] = [];
  for (;;) {
    params.set("offset", String(result.length));
    const page = await fetchJson<{ sessions: SessionRecord[]; total: number }>(
      `${readApi(demo)}/sessions?${params}`, { signal },
    );
    result.push(...page.sessions);
    if (!page.sessions.length || result.length >= page.total) return result;
  }
}

export function fetchNotes(start: string, end: string, signal: AbortSignal) {
  return fetchJson<Record<string, string>>(`/api/notes?${new URLSearchParams({ start, end })}`, { signal });
}

export function saveNote(date: string, note: string) {
  return fetchJson<{ note: string }>(`/api/notes/${date}`, {
    method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note }),
  });
}

export function fetchSessionDetail(sessionId: number, demo = false): Promise<SessionDetailResponse> {
  return fetchJson<SessionDetailResponse>(`${readApi(demo)}/sessions/${sessionId}`);
}

export function fetchWaveforms(
  sessionId: number,
  startMs: number,
  endMs: number,
  maxPoints = 1800,
  signal?: AbortSignal,
  demo = false,
): Promise<WaveformResponse> {
  const qs = new URLSearchParams({
    channels: "flow,mask_pressure,therapy_pressure,leak_total,leak_unintentional",
    start_ms: String(Math.floor(startMs)),
    end_ms: String(Math.ceil(endMs)),
    max_points: String(maxPoints),
  });
  return fetchJson<WaveformResponse>(`${readApi(demo)}/sessions/${sessionId}/waveforms?${qs.toString()}`, {
    signal,
  });
}

export interface DroppedFileItem {
  file: File;
  relativePath: string;
}

export function uploadDroppedFiles(items: DroppedFileItem[]): Promise<UploadResponse> {
  const form = new FormData();
  for (const item of items) {
    form.append("files", item.file, item.file.name);
    form.append("relative_paths", item.relativePath);
  }
  return fetchJson<UploadResponse>("/api/import/upload", {
    method: "POST",
    body: form,
  });
}

export function triggerEzShareSync(url?: string): Promise<UploadResponse> {
  const qs = url ? `?url=${encodeURIComponent(url)}` : "";
  return fetchJson<UploadResponse>(`/api/import/ezshare${qs}`, {
    method: "POST",
  });
}

export function triggerBleSync(options?: {
  address?: string;
  maxSessions?: number;
  fullResync?: boolean;
}): Promise<UploadResponse> {
  const qs = new URLSearchParams();
  if (options?.address) qs.set("address", options.address);
  if (options?.maxSessions) qs.set("max_sessions", String(options.maxSessions));
  if (options?.fullResync) qs.set("full_resync", "true");
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return fetchJson<UploadResponse>(`/api/import/ble${suffix}`, {
    method: "POST",
  });
}

// Recursive FileSystemEntry traversal so dropping a macOS SD card folder works natively
type FsEntry = {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  fullPath: string;
  file?: (cb: (f: File) => void, err?: (e: unknown) => void) => void;
  createReader?: () => {
    readEntries: (cb: (entries: FsEntry[]) => void, err?: (e: unknown) => void) => void;
  };
};

async function walkEntry(entry: FsEntry, prefix: string, out: DroppedFileItem[]): Promise<void> {
  if (entry.isFile && entry.file) {
    const file = await new Promise<File>((resolve, reject) => {
      entry.file!(resolve, reject);
    });
    out.push({ file, relativePath: prefix ? `${prefix}/${entry.name}` : entry.name });
    return;
  }
  if (entry.isDirectory && entry.createReader) {
    const reader = entry.createReader();
    const readBatch = (): Promise<FsEntry[]> =>
      new Promise((resolve, reject) => reader.readEntries(resolve, reject));
    const dirPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
    for (;;) {
      const batch = await readBatch();
      if (!batch.length) break;
      for (const child of batch) {
        await walkEntry(child, dirPrefix, out);
      }
    }
  }
}

export async function extractDroppedItems(dataTransfer: DataTransfer): Promise<DroppedFileItem[]> {
  const items = Array.from(dataTransfer.items || []);
  const out: DroppedFileItem[] = [];
  const entries: FsEntry[] = [];

  for (const item of items) {
    const webkitItem = item as DataTransferItem & { webkitGetAsEntry?: () => FsEntry | null };
    if (typeof webkitItem.webkitGetAsEntry === "function") {
      const entry = webkitItem.webkitGetAsEntry();
      if (entry) entries.push(entry);
    }
  }

  if (entries.length > 0) {
    for (const entry of entries) {
      await walkEntry(entry, "", out);
    }
    return out;
  }

  for (const file of Array.from(dataTransfer.files || [])) {
    const rel = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
    out.push({ file, relativePath: rel });
  }
  return out;
}

export function formatHours(hours: number | null | undefined): string {
  if (hours == null || Number.isNaN(hours)) return "—";
  const totalMin = Math.round(hours * 60);
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return `${h}h ${String(m).padStart(2, "0")}m`;
}

export function formatNum(val: number | null | undefined, digits = 1): string {
  if (val == null || Number.isNaN(val)) return "—";
  return val.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
