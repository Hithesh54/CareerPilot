import type { Metadata } from "next";

import { Discovered } from "@/components/private/Discovered";

export const metadata: Metadata = { title: "Discovered roles · CareerPilot" };

export default function Page() {
  return <Discovered />;
}
