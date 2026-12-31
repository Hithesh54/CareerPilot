import { notFound } from "next/navigation";

import { ApplicationPage } from "@/components/private/ApplicationPage";

export default async function Page({ params }: PageProps<"/applications/[id]">) {
  const { id } = await params;
  if (!/^[1-9]\d{0,9}$/.test(id)) notFound();
  return <ApplicationPage id={Number(id)} />;
}
