"use client";

import { useQuery } from "@tanstack/react-query";
import { CircleAlert, CircleCheck } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { DashboardRoot } from "@/components/dashboard/provider";
import { privateApi, realProvider } from "@/lib/real-provider";

const LINKS = [["/", "Jobs"], ["/discovered", "Discovered"]] as const;

function HealthNote() {
  const { data, error } = useQuery({ queryKey: ["health"], queryFn: privateApi.health, refetchInterval: 60_000 });
  if (!data && !error) return null;
  const problems = error
    ? [error.message]
    : [
        !data!.database && "Database unavailable",
        ...Object.entries(data!.models).map(([name, ready]) => !ready && `${name} unavailable`),
        ...data!.sources.map((s) => s.error && `${s.name} scan failed`),
        data!.lastScanStatus === "failed" && "Last scan failed",
      ].filter(Boolean);
  const when = data?.lastScanAt
    ? new Date(data.lastScanAt).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
    : "never";
  const Icon = problems.length ? CircleAlert : CircleCheck;
  return (
    <p className="flex items-center gap-2 text-sm text-muted">
      <Icon aria-hidden size={16} className={problems.length ? "text-warn" : "text-good"} />
      {problems.length ? problems.join(" · ") : `Last scan ${when}`}
    </p>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  return (
    <DashboardRoot provider={realProvider}>
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex max-w-[90rem] flex-wrap items-center gap-x-8 gap-y-2 px-4 py-3 sm:px-6">
          <Link href="/" className="text-lg font-semibold">CareerPilot</Link>
          <nav aria-label="Main" className="flex gap-1">
            {LINKS.map(([href, name]) => (
              <Link key={href} href={href} aria-current={path === href ? "page" : undefined}
                className="flex min-h-11 items-center rounded-lg px-3 font-medium text-muted hover:text-ink aria-[current]:bg-raised aria-[current]:text-ink">
                {name}
              </Link>
            ))}
          </nav>
          <div className="sm:ml-auto"><HealthNote /></div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-[90rem] px-4 py-6 sm:px-6">{children}</main>
    </DashboardRoot>
  );
}
