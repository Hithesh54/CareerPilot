"use client";

import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { Count, Metrics } from "@/lib/contracts";
import { familyName } from "./labels";

function CountBars({ title, note, rows }: { title: string; note: string; rows: Count[] }) {
  return (
    <figure className="rounded-xl border border-line bg-surface p-5">
      <figcaption>
        <h3 className="font-semibold">{title}</h3>
        <p className="text-sm text-muted">{note}</p>
      </figcaption>
      <div aria-hidden className="mt-3" style={{ height: rows.length * 36 + 8 }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} layout="vertical" margin={{ top: 0, right: 32, bottom: 0, left: 0 }} accessibilityLayer={false}>
            <XAxis type="number" hide domain={[0, "dataMax"]} />
            <YAxis
              type="category"
              dataKey="key"
              width={138}
              axisLine={{ stroke: "var(--line)" }}
              tickLine={false}
              interval={0}
              tick={{ fill: "var(--muted)", fontSize: 13 }}
            />
            <Tooltip
              cursor={{ fill: "var(--raised)" }}
              formatter={(value) => [value, "Jobs"]}
              contentStyle={{ background: "var(--surface)", border: "1px solid var(--line)", borderRadius: 8, color: "var(--ink)" }}
              itemStyle={{ color: "var(--ink)" }}
            />
            <Bar dataKey="count" fill="var(--bar)" barSize={16} radius={[0, 4, 4, 0]} isAnimationActive={false}>
              <LabelList dataKey="count" position="right" fill="var(--ink)" fontSize={13} />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <table className="sr-only">
        <caption>{title}</caption>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}><th scope="row">{row.key}</th><td>{row.count}</td></tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

export function Charts({ metrics }: { metrics: Metrics }) {
  const families = metrics.byFamily.map((row) => ({ ...row, key: familyName(row.key) }));
  return (
    <>
      <CountBars title="Match scores" note="Jobs in each score range" rows={[...metrics.scoreBands].reverse()} />
      <CountBars title="Role areas" note="A job can count in more than one" rows={families} />
    </>
  );
}
