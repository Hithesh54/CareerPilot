"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { JobDetails } from "@/components/dashboard/JobDetails";
import { LoadError } from "@/components/dashboard/ui";
import { privateApi } from "@/lib/real-provider";

export function ApplicationPage({ id }: { id: number }) {
  const { data, error, refetch } = useQuery({ queryKey: ["application", id], queryFn: () => privateApi.application(id) });
  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <Link href="/" className="inline-flex min-h-11 items-center gap-2 font-medium text-accent"><ArrowLeft aria-hidden size={18} />All jobs</Link>
      <div className="rounded-xl border border-line bg-surface p-5 sm:p-8">
        {error ? <LoadError error={error} retry={() => refetch()} /> : data ? <JobDetails jobId={data.id} /> : <p role="status" className="text-muted">Loading…</p>}
      </div>
    </div>
  );
}
