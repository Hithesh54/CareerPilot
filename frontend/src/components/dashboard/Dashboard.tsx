"use client";

import { X } from "lucide-react";
import { useDeferredValue, useEffect, useRef, useState } from "react";

import type { JobFilters, Metrics } from "@/lib/contracts";
import { Charts } from "./Charts";
import { JobDetails } from "./JobDetails";
import { JobList, NO_FILTERS } from "./JobList";
import { useMetrics } from "./provider";
import { LoadError } from "./ui";

function Figures({ metrics }: { metrics?: Metrics }) {
  const figures = [
    ["Waiting for review", metrics?.toReview],
    ["Packages ready", metrics?.packagesReady],
    ["Submitted", metrics?.submitted],
    ["Average match", metrics && (metrics.averageScore === null ? "–" : Math.round(metrics.averageScore))],
  ] as const;
  return (
    <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line lg:grid-cols-4">
      {figures.map(([label, value]) => (
        <div key={label} className="flex flex-col-reverse justify-end bg-surface p-5">
          <dt className="text-[15px] text-muted">{label}</dt>
          <dd className="text-4xl font-semibold tabular-nums">{value ?? "…"}</dd>
        </div>
      ))}
    </dl>
  );
}

function Drawer({ jobId, onClose }: { jobId: number; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby="job-title"
      className="drawer overflow-y-auto bg-surface text-ink"
      onCancel={(e) => { e.preventDefault(); onClose(); }}
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div className="relative min-h-full p-5 sm:p-8">
        <button type="button" onClick={onClose} aria-label="Close details" className="sticky top-0 z-10 float-right ml-3 grid size-11 cursor-pointer place-items-center rounded-lg border border-line bg-surface hover:bg-raised">
          <X aria-hidden size={20} />
        </button>
        <JobDetails jobId={jobId} titleId="job-title" />
      </div>
    </dialog>
  );
}

export function Dashboard() {
  const [filters, setFilters] = useState<JobFilters>(NO_FILTERS);
  const [openJob, setOpenJob] = useState<number | null>(null);
  const metrics = useMetrics();
  // Typing stays quick while the list catches up.
  const settled = useDeferredValue(filters);
  return (
    <div className="space-y-5">
      <Figures metrics={metrics.data} />
      {metrics.error && !metrics.data && <LoadError error={metrics.error} retry={() => metrics.refetch()} />}
      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_22rem]">
        <JobList filters={filters} shown={settled} onChange={setFilters} onOpen={setOpenJob} />
        <aside aria-label="Charts" className="grid gap-5 md:grid-cols-2 xl:grid-cols-1">
          {metrics.data && <Charts metrics={metrics.data} />}
        </aside>
      </div>
      {openJob !== null && <Drawer key={openJob} jobId={openJob} onClose={() => setOpenJob(null)} />}
    </div>
  );
}
