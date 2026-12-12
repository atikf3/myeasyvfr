import type { Metadata, Viewport } from "next";
import "./globals.css";
import Observability from "../components/Observability";

export const metadata: Metadata = {
  title: "myEasyVFR — VFR briefing assistant",
  description:
    "Lightweight VFR flight-briefing assistant for Swiss student and club pilots. Decision support, not a decision-maker.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#0b1020" },
    { media: "(prefers-color-scheme: light)", color: "#eef2f9" },
  ],
};

// Apply the saved (or system-preferred) theme before first paint to avoid a
// flash of the wrong palette. Mirrors the logic in lib/theme.ts.
const themeInit = `(function(){try{var t=localStorage.getItem('theme');if(t!=='light'&&t!=='dark'){t=matchMedia('(prefers-color-scheme: light)').matches?'light':'dark';}document.documentElement.dataset.theme=t;}catch(e){document.documentElement.dataset.theme='dark';}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInit }} />
      </head>
      <body className="bg-grid min-h-screen">
        <Observability />
        {children}
      </body>
    </html>
  );
}
