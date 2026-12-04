"use client";

import dynamic from "next/dynamic";

import type { ManuscriptRichDocProps } from "@/components/ManuscriptRichDocEditor";

// Tiptap touches the DOM when it mounts, so the editor is loaded only on the client.
const ManuscriptRichDocEditor = dynamic(
  () => import("./ManuscriptRichDocEditor").then((module) => module.ManuscriptRichDocEditor),
  {
    ssr: false,
    loading: () => <p className="muted">正在加载富文本编辑器…</p>,
  },
);

export function ManuscriptRichDoc(props: ManuscriptRichDocProps) {
  return <ManuscriptRichDocEditor {...props} />;
}
