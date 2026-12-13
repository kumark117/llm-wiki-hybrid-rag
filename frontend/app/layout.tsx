import type { ReactNode } from "react";
import "../styles/glass.css";

export const metadata = { title: "LLM Wiki · Hybrid RAG" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (<html lang="en"><body>{children}</body></html>);
}
