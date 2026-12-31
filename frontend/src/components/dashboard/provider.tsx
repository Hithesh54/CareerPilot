"use client";

import {
  keepPreviousData,
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { createContext, useContext, useState, type ReactNode } from "react";

import type { DashboardProvider, JobDetail, JobFilters, NextStatus } from "@/lib/contracts";

const Context = createContext<DashboardProvider | null>(null);
const POLL = 5000;

export function DashboardRoot({ provider, children }: { provider: DashboardProvider; children: ReactNode }) {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 10_000 } } }),
  );
  return (
    <QueryClientProvider client={client}>
      <Context.Provider value={provider}>{children}</Context.Provider>
    </QueryClientProvider>
  );
}

export function useProvider(): DashboardProvider {
  const provider = useContext(Context);
  if (!provider) throw new Error("DashboardRoot is missing");
  return provider;
}

export function useJobs(filters: JobFilters) {
  const provider = useProvider();
  return useQuery({
    queryKey: ["jobs", filters],
    queryFn: () => provider.listJobs(filters),
    placeholderData: keepPreviousData,
    // Check back while a package is being written.
    refetchInterval: (query) =>
      query.state.data?.items.some((j) => j.packageState === "queued" || j.recommendation === "unscored")
        ? POLL
        : false,
  });
}

export function useMetrics() {
  const provider = useProvider();
  return useQuery({ queryKey: ["metrics"], queryFn: () => provider.getMetrics() });
}

export function useJob(id: number) {
  const provider = useProvider();
  return useQuery({
    queryKey: ["job", id],
    queryFn: () => provider.getJob(id),
    refetchInterval: (query) =>
      query.state.data?.packageState === "queued" || query.state.data?.recommendation === "unscored"
        ? POLL
        : false,
  });
}

function useAfterChange() {
  const client = useQueryClient();
  return (job: JobDetail) => {
    client.setQueryData(["job", job.id], job);
    client.invalidateQueries({ queryKey: ["jobs"] });
    client.invalidateQueries({ queryKey: ["metrics"] });
  };
}

export function useGenerate() {
  const provider = useProvider();
  return useMutation({
    mutationFn: (jobId: number) => provider.generatePreview(jobId),
    onSuccess: useAfterChange(),
  });
}

export function useChangeStatus() {
  const provider = useProvider();
  return useMutation({
    mutationFn: (change: { applicationId: number; status: NextStatus; confirmation?: string }) =>
      provider.updateStatus(change.applicationId, change.status, change.confirmation),
    onSuccess: useAfterChange(),
  });
}
