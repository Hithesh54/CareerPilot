import {
  CheckCheck,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleHelp,
  CircleX,
  FileCheck2,
  LoaderCircle,
  type LucideIcon,
} from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import type { ApplicationStatus, PackageState } from "@/lib/contracts";
import { STATUS } from "./labels";

const TONE = {
  plain: "bg-raised text-muted",
  accent: "bg-accent-soft text-accent",
  good: "bg-good-soft text-good",
  warn: "bg-warn-soft text-warn",
  bad: "bg-bad-soft text-bad",
};
export type Tone = keyof typeof TONE;

const LOOK: Record<ApplicationStatus, [LucideIcon, Tone]> = {
  not_started: [CircleDashed, "plain"],
  queued: [LoaderCircle, "accent"],
  draft_ready: [FileCheck2, "accent"],
  reviewed: [CircleCheck, "good"],
  rejected: [CircleX, "plain"],
  confirmation_pending: [CircleAlert, "warn"],
  submitted: [CheckCheck, "good"],
};

export function Pill({ icon: Icon, tone, children }: { icon?: LucideIcon; tone: Tone; children: ReactNode }) {
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[13px] font-medium ${TONE[tone]}`}>
      {Icon && <Icon aria-hidden size={14} />}
      {children}
    </span>
  );
}

export function StatusPill({ status, packageState }: { status: ApplicationStatus; packageState: PackageState }) {
  if (status === "queued" && (packageState === "blocked" || packageState === "failed")) {
    return <Pill icon={CircleAlert} tone="bad">{packageState === "blocked" ? "Needs a fix" : "Draft failed"}</Pill>;
  }
  const [icon, tone] = LOOK[status];
  return <Pill icon={icon} tone={tone}>{STATUS[status]}</Pill>;
}

export const RESULT = {
  met: { icon: CircleCheck, label: "Met", color: "text-good" },
  not_met: { icon: CircleX, label: "Not met", color: "text-bad" },
  unknown: { icon: CircleHelp, label: "Check this", color: "text-warn" },
};

const BUTTON = {
  primary: "bg-accent-strong text-white hover:brightness-110",
  secondary: "border border-line bg-surface text-ink hover:bg-raised",
  quiet: "text-muted hover:bg-raised hover:text-ink",
};

export const buttonClass = (kind: keyof typeof BUTTON = "secondary") =>
  `inline-flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-lg px-4 text-[15px] font-medium transition-colors disabled:cursor-default disabled:opacity-55 ${BUTTON[kind]}`;

export function Button({ kind, className = "", ...rest }: ComponentProps<"button"> & { kind?: keyof typeof BUTTON }) {
  return <button type="button" className={`${buttonClass(kind)} ${className}`} {...rest} />;
}

export const fieldClass =
  "min-h-11 w-full rounded-lg border border-line bg-surface px-3 text-base text-ink placeholder:text-muted";

export function Meter({ value }: { value: number }) {
  return (
    <span aria-hidden className="block h-1.5 w-full overflow-hidden rounded-full bg-accent-soft">
      <span className="block h-full rounded-full bg-(--bar)" style={{ width: `${Math.round(value * 100)}%` }} />
    </span>
  );
}

export function Message({ tone = "bad", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <p role={tone === "bad" ? "alert" : undefined} className={`rounded-lg px-4 py-3 text-[15px] ${TONE[tone]}`}>
      {children}
    </p>
  );
}

export function LoadError({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 p-5">
      <p className="text-bad">{error.message}</p>
      <Button onClick={retry}>Try again</Button>
    </div>
  );
}

export function Pager({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (page: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  if (pages === 1) return null;
  return (
    <nav aria-label="Pages" className="flex items-center justify-between gap-3 border-t border-line px-4 py-3">
      <Button disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</Button>
      <span className="text-sm text-muted">Page {page} of {pages}</span>
      <Button disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</Button>
    </nav>
  );
}
