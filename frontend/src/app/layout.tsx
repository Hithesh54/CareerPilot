import type { Metadata } from "next";
import { Geist } from "next/font/google";

import { Shell } from "@/components/private/Shell";
import "./globals.css";

const geist = Geist({ variable: "--font-geist", subsets: ["latin"] });

export const metadata: Metadata = { title: "CareerPilot", robots: { index: false } };

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geist.variable} antialiased`}>
      <body><Shell>{children}</Shell></body>
    </html>
  );
}
