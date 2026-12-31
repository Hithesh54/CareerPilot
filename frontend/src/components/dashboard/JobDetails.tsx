"use client";

import { Download, ExternalLink, LoaderCircle } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";

import type { JobDetail, NextStatus } from "@/lib/contracts";
import { day, DOCUMENT, familyName, PART, RECOMMENDATION } from "./labels";
import { useChangeStatus, useGenerate, useJob, useProvider } from "./provider";
import { Button, buttonClass, fieldClass, LoadError, Message, Meter, RESULT, StatusPill } from "./ui";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-3 border-t border-line pt-5">
      <h3 className="text-lg font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function SubmittedForm({ onSave, busy }: { onSave: (confirmation: string) => void; busy: boolean }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  if (!open) return <Button kind="primary" onClick={() => setOpen(true)}>I submitted this…</Button>;
  const save = (event: FormEvent) => {
    event.preventDefault();
    onSave(text.trim());
  };
  return (
    <form onSubmit={save} className="w-full space-y-3 rounded-lg bg-raised p-4">
      <label className="block">
        <span className="mb-1 block font-medium">How do you know it was received?</span>
        <input
          autoFocus required minLength={3} maxLength={300} className={fieldClass} value={text}
          onChange={(e) => setText(e.target.value)} placeholder="Receipt number, or “confirmation email Jan 4”"
        />
      </label>
      <p className="text-sm text-muted">This records an application you sent yourself. It can’t be undone here.</p>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" kind="primary" disabled={busy || text.trim().length < 3}>Record as submitted</Button>
        <Button kind="quiet" onClick={() => setOpen(false)}>Cancel</Button>
      </div>
    </form>
  );
}

function Actions({ job }: { job: JobDetail }) {
  const generate = useGenerate();
  const change = useChangeStatus();
  const busy = generate.isPending || change.isPending;
  const move = (status: NextStatus, confirmation?: string) =>
    job.applicationId !== null && change.mutate({ applicationId: job.applicationId, status, confirmation });
  const error = generate.error ?? change.error;
  const failed = job.packageState === "blocked" || job.packageState === "failed";
  const canGenerate =
    job.recommendation !== "unscored" && job.recommendation !== "not_eligible" &&
    (job.status === "not_started" || (job.status === "queued" && failed) ||
      (["draft_ready", "reviewed"].includes(job.status) && job.package?.outdated) ||
      (job.status === "rejected" && job.packageState !== "ready"));
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {canGenerate && (
          <Button kind={job.package?.outdated ? "secondary" : "primary"} disabled={busy} onClick={() => generate.mutate(job.id)}>
            {generate.isPending ? "Starting…" : failed || job.package?.outdated ? "Write it again" : "Generate package"}
          </Button>
        )}
        {job.status === "draft_ready" && <Button kind="primary" disabled={busy} onClick={() => move("reviewed")}>Mark as reviewed</Button>}
        {(job.status === "reviewed" || job.status === "confirmation_pending") && (
          <SubmittedForm busy={busy} onSave={(text) => move("submitted", text)} />
        )}
        {job.status === "reviewed" && <Button disabled={busy} onClick={() => move("draft_ready")}>Back to draft</Button>}
        {job.status === "confirmation_pending" && <Button disabled={busy} onClick={() => move("reviewed")}>It wasn’t received</Button>}
        {["queued", "draft_ready", "reviewed"].includes(job.status) && (
          <Button kind="quiet" disabled={busy} onClick={() => move("rejected")}>Reject</Button>
        )}
        {job.status === "rejected" && job.packageState === "ready" && (
          <Button disabled={busy} onClick={() => move("draft_ready")}>Bring back</Button>
        )}
      </div>
      {error && <Message>{error.message}</Message>}
    </div>
  );
}

function Package({ job }: { job: JobDetail }) {
  const { documentUrl, packageNote } = useProvider();
  const pack = job.package;
  if (job.packageState === "queued") {
    return (
      <p role="status" className="flex items-center gap-2 text-muted">
        <LoaderCircle aria-hidden size={18} className="motion-safe:animate-spin" />
        Writing and checking the package. This usually takes a minute or two.
      </p>
    );
  }
  if (!pack) return <p className="text-muted">No package yet.</p>;
  return (
    <div className="space-y-4">
      {packageNote && <Message tone="accent">{packageNote}</Message>}
      {pack.outdated && <Message tone="warn">Your profile changed after this was written.</Message>}
      {pack.problems.length > 0 && (
        <Message>Fix before using: {pack.problems.join(". ")}</Message>
      )}
      {documentUrl && job.applicationId !== null && pack.documents.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {pack.documents.map((d) => (
            <li key={d.kind + d.format}>
              <a className={buttonClass()} href={documentUrl(job.applicationId!, d)} target="_blank" rel="noreferrer">
                <Download aria-hidden size={16} />{DOCUMENT[d.kind]} {d.format.toUpperCase()}
              </a>
            </li>
          ))}
        </ul>
      )}
      {pack.letter.length > 0 && (
        <article aria-label="Cover letter" className="space-y-3 rounded-lg border border-line bg-raised p-5 leading-relaxed">
          {pack.letter.map((text, i) => <p key={i}>{text}</p>)}
        </article>
      )}
      <p className="text-sm text-muted">{pack.wordCount} words · Written {day(pack.createdAt)}</p>
      {pack.checkByEye.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[15px] font-medium">Check by eye ({pack.checkByEye.length})</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-[15px] text-muted">
            {pack.checkByEye.map((note) => <li key={note}>{note}</li>)}
          </ul>
        </details>
      )}
    </div>
  );
}

function Match({ job }: { job: JobDetail }) {
  if (job.score === null) return <p className="text-muted">This job is waiting to be scored.</p>;
  const used = job.scoreParts.filter((p) => p.value !== null).reduce((sum, p) => sum + p.weight, 0);
  return (
    <div className="space-y-5">
      <p>{job.explanation}</p>
      <dl className="space-y-3">
        {job.scoreParts.map((part) => (
          <div key={part.key} className="grid grid-cols-[7rem_minmax(0,1fr)_4.5rem] items-center gap-3 text-[15px]">
            <dt>{PART[part.key] ?? part.key}</dt>
            {part.value === null ? (
              <dd className="col-span-2 text-muted">Not disclosed, so not counted</dd>
            ) : (
              <>
                <dd aria-hidden><Meter value={part.value} /></dd>
                <dd className="text-right tabular-nums text-muted">{Math.round(part.value * part.weight)} of {part.weight}</dd>
              </>
            )}
          </div>
        ))}
      </dl>
      {used < 100 && <p className="text-sm text-muted">Points are out of {used} and scaled to 100.</p>}
      <div className="grid gap-5 sm:grid-cols-2">
        <div>
          <h4 className="mb-2 font-medium">Skills with evidence</h4>
          {job.matchedSkills.length === 0 && <p className="text-[15px] text-muted">None found</p>}
          <ul className="space-y-2 text-[15px]">
            {job.matchedSkills.map((m) => (
              <li key={m.skill}>{m.skill}<span className="block text-sm text-muted">{m.evidence.join(", ")}</span></li>
            ))}
          </ul>
        </div>
        <div>
          <h4 className="mb-2 font-medium">Missing from profile</h4>
          {job.missingSkills.length === 0 && <p className="text-[15px] text-muted">Nothing found</p>}
          <ul className="space-y-2 text-[15px]">{job.missingSkills.map((s) => <li key={s}>{s}</li>)}</ul>
        </div>
      </div>
    </div>
  );
}

export function JobDetails({ jobId, titleId }: { jobId: number; titleId?: string }) {
  const query = useJob(jobId);
  const { detailUrl, notice } = useProvider();
  if (query.error && !query.data) return <LoadError error={query.error} retry={() => query.refetch()} />;
  if (!query.data) return <p className="p-5 text-muted" role="status">Loading…</p>;
  const job = query.data;
  const open = job.checks.filter((c) => c.result !== "met").length;
  return (
    <div className="space-y-6">
      <header className="space-y-3">
        {notice && <p className="pr-14 text-sm font-medium text-accent">{notice}</p>}
        <div>
          <h2 id={titleId} className="text-2xl font-semibold leading-tight">{job.title}</h2>
          <p className="mt-1 text-muted">{job.employer} · {job.location || "Location not stated"}</p>
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span className="text-3xl font-semibold tabular-nums">{job.score === null ? "–" : Math.round(job.score)}</span>
          <span className="text-[15px] text-muted">{RECOMMENDATION[job.recommendation]}</span>
          <StatusPill status={job.status} packageState={job.packageState} />
        </div>
        <p className="text-sm text-muted">
          {job.roleFamilies.map(familyName).join(", ")}{job.roleFamilies.length > 0 && " · "}Found {day(job.firstSeenAt)}
        </p>
        {job.status === "submitted" && job.submittedAt && (
          <Message tone="good">Submitted {day(job.submittedAt)}. {job.confirmation}</Message>
        )}
        {job.status === "confirmation_pending" && (
          <Message tone="warn">The form never confirmed receipt. Check the employer’s portal before trying again.</Message>
        )}
        <Actions key={job.status} job={job} />
        <div className="flex flex-wrap gap-x-5 gap-y-2 text-[15px]">
          {job.jobUrl && (
            <a className="inline-flex min-h-8 items-center gap-1.5 font-medium text-accent underline-offset-4 hover:underline" href={job.jobUrl} target="_blank" rel="noopener noreferrer">
              Open posting <ExternalLink aria-hidden size={15} />
            </a>
          )}
          {detailUrl && job.applicationId !== null && (
            <a className="inline-flex min-h-8 items-center font-medium text-accent underline-offset-4 hover:underline" href={detailUrl(job.applicationId)}>
              Open as a page
            </a>
          )}
        </div>
      </header>

      <Section title="Application package"><Package job={job} /></Section>

      <Section title={open ? `Requirements · ${open} to check` : "Requirements"}>
        {job.checks.length === 0 && <p className="text-muted">No strict requirements were found. Read the posting to be sure.</p>}
        <ul className="space-y-3">
          {[...job.checks].sort((a, b) => Number(a.result === "met") - Number(b.result === "met")).map((check, i) => {
            const { icon: Icon, label, color } = RESULT[check.result];
            return (
              <li key={i} className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-3 text-[15px]">
                <Icon aria-hidden size={18} className={`mt-0.5 ${color}`} />
                <div>
                  <p>{check.requirement}</p>
                  <p className="text-sm text-muted"><span className={`font-medium ${color}`}>{label}</span>{check.note && ` · ${check.note}`}</p>
                </div>
              </li>
            );
          })}
        </ul>
        {job.flags.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-[15px] text-warn">{job.flags.map((f) => <li key={f}>{f}</li>)}</ul>
        )}
      </Section>

      <Section title="Why this score"><Match job={job} /></Section>

      <details className="border-t border-line pt-5">
        <summary className="cursor-pointer text-lg font-semibold">Job description</summary>
        <p className="mt-3 whitespace-pre-line text-[15px] leading-relaxed [overflow-wrap:anywhere]">{job.description}</p>
      </details>
    </div>
  );
}
