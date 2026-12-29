import type { Metadata } from "next";
import localFont from "next/font/local";
import "./globals.css";

/**
 * Pine & Clay (owner, 2026-11-27): IBM Plex Sans (SIL OFL 1.1). The file is in the
 * repo because next/font/google downloads it on every build, and a failed download
 * failed the deploy (2026-12-29). `variable` feeds --font-app-sans, which
 * globals.css maps to --font-sans.
 */
const plexSans = localFont({
  src: "./ibm-plex-sans-latin.woff2",
  weight: "100 700",
  variable: "--font-app-sans",
  fallback: ["system-ui", "sans-serif"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "iSN Admin Console",
  description: "Chatbot platform admin console.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`h-full antialiased ${plexSans.variable}`}>
      <body className="min-h-full flex flex-col">{children}</body>
    </html>
  );
}
