"use client";

import { Flag, Search } from "lucide-react";
import type { ReactNode } from "react";

import type { JobFilters, JobSummary } from "@/lib/contracts";
import { FAMILY, familyName, RECOMMENDATION, STATUS, TIER } from "./labels";
import { useJobs } from "./provider";
import { Button, fieldClass, LoadError, Meter, Pager, StatusPill } from "./ui";

export const NO_FILTERS: JobFilters = {
  view: "review", search: "", status: "", family: "", tier: "", sort: "score", page: 1,
};

export function Select({ label, value, onChange, children }: { label: string; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return (
    <label className="block min-w-0">
      <span className="mb-1 block text-sm text-muted">{label}</span>
      <select className={fieldClass} value={value} onChange={(e) => onChange(e.target.value)}>{children}</select>
    </label>
  );
}

export const options = (names: Record<string, string>) =>
  Object.entries(names).map(([key, name]) => <option key={key} value={key}>{name}</option>);

function Row({ job, onOpen }: { job: JobSummary; onOpen: (id: number) => void }) {
  return (
    <li className="border-t border-line first:border-t-0">
      <button
        type="button"
        onClick={() => onOpen(job.id)}
        className="grid w-full cursor-pointer grid-cols-[minmax(0,1fr)_auto] items-center gap-x-5 gap-y-3 px-5 py-4 text-left hover:bg-raised focus-visible:-outline-offset-2 md:grid-cols-[minmax(0,1fr)_8.5rem_9.5rem]"
      >
        <span className="min-w-0">
          <span className="block font-semibold leading-snug">{job.title}</span>
          <span className="mt-0.5 block text-[15px] text-muted">{job.employer} · {job.location || "Location not stated"}</span>
          <span className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1 text-[13px] text-muted">
            {job.roleFamilies.map((f) => <span key={f}>{familyName(f)}</span>)}
            {job.flagCount > 0 && (
              <span className="inline-flex items-center gap-1 text-warn">
                <Flag aria-hidden size={12} />{job.flagCount} to check
              </span>
            )}
            {job.closed && <span className="text-bad">Posting closed</span>}
          </span>
        </span>
        <span className="w-20 md:w-auto">
          <span className="block text-2xl font-semibold leading-none tabular-nums">
            {job.score === null ? "–" : Math.round(job.score)}
          </span>
          <span className="my-1.5 block"><Meter value={(job.score ?? 0) / 100} /></span>
          <span className="block text-[13px] text-muted">{RECOMMENDATION[job.recommendation]}</span>
        </span>
        <span className="col-span-2 md:col-span-1 md:justify-self-end">
          <StatusPill status={job.status} packageState={job.packageState} />
        </span>
      </button>
    </li>
  );
}

export function JobList({ filters, shown, onChange, onOpen }: { filters: JobFilters; shown: JobFilters; onChange: (filters: JobFilters) => void; onOpen: (id: number) => void }) {
  const jobs = useJobs(shown);
  const set = (change: Partial<JobFilters>) => onChange({ ...filters, page: 1, ...change });
  const narrowed = filters.search || filters.status || filters.family || filters.tier;
  return (
    <section aria-labelledby="jobs-heading" className="rounded-xl border border-line bg-surface">
      <div className="space-y-4 border-b border-line p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="jobs-heading" className="text-xl font-semibold">
            {filters.view === "review" ? "Review queue" : "All jobs"}{" "}
            <span className="font-normal text-muted" aria-live="polite">{jobs.data?.total ?? ""}</span>
          </h2>
          <div role="group" aria-label="Which jobs to show" className="flex rounded-lg bg-raised p-1">
            {(["review", "all"] as const).map((view) => (
              <button
                key={view}
                type="button"
                aria-pressed={filters.view === view}
                onClick={() => set({ view, status: "" })}
                className="min-h-9 cursor-pointer rounded-md px-3 text-[15px] font-medium text-muted aria-pressed:bg-surface aria-pressed:text-ink aria-pressed:shadow-sm"
              >
                {view === "review" ? "To review" : "All"}
              </button>
            ))}
          </div>
        </div>
        <label className="relative block">
          <span className="sr-only">Search jobs</span>
          <Search aria-hidden size={18} className="absolute left-3 top-3.5 text-muted" />
          <input
            type="search"
            maxLength={100}
            className={`${fieldClass} pl-10`}
            placeholder="Search title, employer or city"
            value={filters.search}
            onChange={(e) => set({ search: e.target.value })}
          />
        </label>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Select label="Role area" value={filters.family} onChange={(family) => set({ family })}>
            <option value="">All areas</option>{options(FAMILY)}
          </Select>
          <Select label="Status" value={filters.status} onChange={(v) => set({ status: v as JobFilters["status"], view: "all" })}>
            <option value="">Any status</option>{options(STATUS)}
          </Select>
          <Select label="Location" value={filters.tier} onChange={(v) => set({ tier: v as JobFilters["tier"] })}>
            <option value="">Anywhere</option>{options(TIER)}
          </Select>
          <Select label="Sort by" value={filters.sort} onChange={(v) => set({ sort: v as JobFilters["sort"] })}>
            <option value="score">Best match</option>
            <option value="newest">Newest</option>
            <option value="employer">Employer</option>
          </Select>
        </div>
      </div>
      {jobs.error && !jobs.data ? (
        <LoadError error={jobs.error} retry={() => jobs.refetch()} />
      ) : !jobs.data ? (
        <p className="p-5 text-muted" role="status">Loading jobs…</p>
      ) : jobs.data.items.length === 0 ? (
        <div className="space-y-3 p-8 text-center">
          <p className="text-muted">
            {narrowed ? "No jobs match these filters." : "Nothing is waiting for you."}
          </p>
          <Button onClick={() => onChange(narrowed ? { ...NO_FILTERS, view: filters.view } : { ...NO_FILTERS, view: "all" })}>
            {narrowed ? "Clear filters" : "Show all jobs"}
          </Button>
        </div>
      ) : (
        <>
          <ul className={jobs.isPlaceholderData ? "opacity-60" : ""}>
            {jobs.data.items.map((job) => <Row key={job.id} job={job} onOpen={onOpen} />)}
          </ul>
          <Pager {...jobs.data} onPage={(page) => onChange({ ...filters, page })} />
        </>
      )}
    </section>
  );
}
