import type { DashboardProvider, JobDetail, Page } from "./contracts";

/** Calls the local proxy only. This file must never be copied to the demo. */
export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  let reply: Response;
  try {
    reply = await fetch(`/api/${path}`, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("The dashboard server isn’t responding");
  }
  if (reply.status === 204) return undefined as T;
  const data = await reply.json().catch(() => null);
  if (!reply.ok) {
    throw new Error(typeof data?.detail === "string" ? data.detail : "Something went wrong. Try again");
  }
  return data as T;
}

export function query(values: object): string {
  const used = Object.entries(values).filter(([, value]) => value !== "" && value !== false);
  return new URLSearchParams(used.map(([key, value]) => [key, String(value)])).toString();
}

export interface DiscoveredRole {
  id: number;
  title: string;
  employer: string;
  location: string;
  locationTier: "preferred" | "remote" | "other" | "unknown";
  roleFamilies: string[];
  url: string | null;
  flags: string[];
  postedAt: string | null;
  hasDescription: boolean;
}

export interface Health {
  database: boolean;
  models: Record<string, boolean>;
  lastScanAt: string | null;
  lastScanStatus: string | null;
  sources: { name: string; lastSuccessAt: string | null; error: string | null }[];
  dryRun: boolean;
}

export const realProvider: DashboardProvider = {
  listJobs: (filters) => api(`jobs?${query(filters)}`),
  getJob: (id) => api(`jobs/${id}`),
  getMetrics: () => api("metrics"),
  generatePreview: (id) => api(`jobs/${id}/generate`, "POST"),
  updateStatus: (id, status, confirmation) => api(`applications/${id}`, "PATCH", { status, confirmation }),
  documentUrl: (id, { kind, format }) => `/api/applications/${id}/documents/${kind}?format=${format}`,
  detailUrl: (id) => `/applications/${id}`,
};

export const privateApi = {
  health: () => api<Health>("health"),
  application: (id: number) => api<JobDetail>(`applications/${id}`),
  discovered: (filters: object) => api<Page<DiscoveredRole>>(`discovered?${query(filters)}`),
  dismiss: (id: number) => api<void>(`discovered/${id}/dismiss`, "POST"),
  restore: (id: number) => api<void>(`discovered/${id}/restore`, "POST"),
  approve: (id: number, body: { description?: string; url?: string }) =>
    api<{ jobId: number }>(`discovered/${id}/approve`, "POST", body),
};
