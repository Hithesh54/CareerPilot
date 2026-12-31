"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Search } from "lucide-react";
import { useDeferredValue, useState, type FormEvent } from "react";

import { options, Select } from "@/components/dashboard/JobList";
import { day, FAMILY, familyName, TIER } from "@/components/dashboard/labels";
import { Button, buttonClass, fieldClass, LoadError, Message, Pager } from "@/components/dashboard/ui";
import { privateApi, type DiscoveredRole } from "@/lib/real-provider";

const START = { search: "", family: "", tier: "", ready: false, page: 1 };
const MIN_DESCRIPTION = 200;

function useRefresh() {
  const client = useQueryClient();
  return () => Promise.all(["discovered", "jobs", "metrics"].map((key) => client.invalidateQueries({ queryKey: [key] })));
}

function Role({ role, onDone }: { role: DiscoveredRole; onDone: (message: string, undo?: number) => void }) {
  const [adding, setAdding] = useState(false);
  const [description, setDescription] = useState("");
  const [url, setUrl] = useState("");
  const refresh = useRefresh();
  const dismiss = useMutation({
    mutationFn: () => privateApi.dismiss(role.id),
    onSuccess: () => { onDone(`Dismissed ${role.title} at ${role.employer}.`, role.id); return refresh(); },
  });
  const approve = useMutation({
    mutationFn: () => privateApi.approve(role.id, { description: description.trim() || undefined, url: url.trim() || undefined }),
    onSuccess: () => { onDone(`Added ${role.title} at ${role.employer} to your jobs. Scoring takes a few minutes.`); return refresh(); },
  });
  const busy = dismiss.isPending || approve.isPending;
  const error = dismiss.error ?? approve.error;
  const save = (event: FormEvent) => { event.preventDefault(); approve.mutate(); };
  return (
    <li className="space-y-3 border-t border-line px-5 py-4 first:border-t-0">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-80">
          <h3 className="font-semibold leading-snug">{role.title}</h3>
          <p className="text-[15px] text-muted">{role.employer} · {role.location || "Location not stated"}</p>
          <p className="mt-1 text-[13px] text-muted">
            {[TIER[role.locationTier], ...role.roleFamilies.map(familyName), role.postedAt && `Posted ${day(role.postedAt)}`].filter(Boolean).join(" · ")}
          </p>
          {role.flags.length > 0 && <p className="mt-1 text-[13px] text-warn">{role.flags.join(" · ")}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {role.url && (
            <a className={buttonClass()} href={role.url} target="_blank" rel="noopener noreferrer">Open posting <ExternalLink aria-hidden size={15} /></a>
          )}
          {role.hasDescription ? (
            <Button kind="primary" disabled={busy} onClick={() => approve.mutate()}>{approve.isPending ? "Adding…" : "Approve"}</Button>
          ) : (
            <Button kind={adding ? "secondary" : "primary"} aria-expanded={adding} onClick={() => setAdding(!adding)}>{adding ? "Cancel" : "Approve…"}</Button>
          )}
          <Button kind="quiet" disabled={busy} onClick={() => dismiss.mutate()} aria-label={`Dismiss ${role.title} at ${role.employer}`}>Dismiss</Button>
        </div>
      </div>
      {adding && (
        <form onSubmit={save} className="space-y-3 rounded-lg bg-raised p-4">
          <label className="block">
            <span className="mb-1 block font-medium">Paste the full job description</span>
            <textarea autoFocus required rows={8} maxLength={60000} className={`${fieldClass} py-2`} value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
          <label className="block">
            <span className="mb-1 block font-medium">Employer’s own link <span className="font-normal text-muted">(optional)</span></span>
            <input type="url" maxLength={2000} className={fieldClass} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://" />
          </label>
          <Button type="submit" kind="primary" disabled={busy || description.trim().length < MIN_DESCRIPTION}>{approve.isPending ? "Adding…" : "Approve and score"}</Button>
          {description && description.trim().length < MIN_DESCRIPTION && <p className="text-sm text-muted">Paste at least {MIN_DESCRIPTION} characters so it can be scored fairly.</p>}
        </form>
      )}
      {error && <Message>{error.message}</Message>}
    </li>
  );
}

export function Discovered() {
  const [filters, setFilters] = useState(START);
  const [notice, setNotice] = useState<{ text: string; undo?: number } | null>(null);
  const shown = useDeferredValue(filters);
  const refresh = useRefresh();
  const roles = useQuery({ queryKey: ["discovered", shown], queryFn: () => privateApi.discovered(shown), placeholderData: keepPreviousData });
  const undo = useMutation({
    mutationFn: privateApi.restore,
    onSuccess: () => { setNotice(null); return refresh(); },
    onError: (error) => setNotice({ text: error.message }),
  });
  const set = (change: Partial<typeof START>) => setFilters({ ...filters, page: 1, ...change });
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">Discovered roles</h1>
        <p className="mt-1 max-w-2xl text-muted">Found on the public internship lists and not scored yet. Approve the ones you like to add them to your jobs.</p>
      </div>
      <section aria-label="Discovered roles" className="rounded-xl border border-line bg-surface">
        <div className="space-y-3 border-b border-line p-5">
          <label className="relative block">
            <span className="sr-only">Search discovered roles</span>
            <Search aria-hidden size={18} className="absolute left-3 top-3.5 text-muted" />
            <input type="search" maxLength={100} className={`${fieldClass} pl-10`} placeholder="Search title, employer or city" value={filters.search} onChange={(e) => set({ search: e.target.value })} />
          </label>
          <div className="grid grid-cols-2 items-end gap-3 md:grid-cols-4">
            <Select label="Location" value={filters.tier} onChange={(tier) => set({ tier })}><option value="">Anywhere</option>{options(TIER)}</Select>
            <Select label="Role area" value={filters.family} onChange={(family) => set({ family })}><option value="">All areas</option>{options(FAMILY)}</Select>
            <label className="col-span-2 flex min-h-11 items-center gap-2.5">
              <input type="checkbox" className="size-5 accent-(--accent)" checked={filters.ready} onChange={(e) => set({ ready: e.target.checked })} />
              Description already saved
            </label>
          </div>
          <p className="text-sm text-muted" aria-live="polite">{roles.data ? `${roles.data.total} waiting` : "Loading…"}</p>
        </div>
        {roles.error && !roles.data ? (
          <LoadError error={roles.error} retry={() => roles.refetch()} />
        ) : roles.data?.items.length === 0 ? (
          <p className="p-8 text-center text-muted">No roles match these filters.</p>
        ) : (
          <>
            <ul className={roles.isPlaceholderData ? "opacity-60" : ""}>
              {roles.data?.items.map((role) => <Role key={role.id} role={role} onDone={(text, id) => setNotice({ text, undo: id })} />)}
            </ul>
            {roles.data && <Pager {...roles.data} onPage={(page) => { setFilters({ ...filters, page }); window.scrollTo({ top: 0 }); }} />}
          </>
        )}
      </section>
      <div role="status" className="sticky bottom-4">
        {notice && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-ink px-4 py-3 text-surface shadow-lg">
            <span>{notice.text}</span>
            <span className="flex gap-4">
              {notice.undo && <button type="button" className="min-h-8 cursor-pointer font-semibold underline" onClick={() => undo.mutate(notice.undo!)}>Undo</button>}
              <button type="button" className="min-h-8 cursor-pointer" onClick={() => setNotice(null)}>Close</button>
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
