"use client";

import { TimeMachine } from "@/components/TimeMachine";
import { Header } from "@/components/ui";

export default function TimeMachinePage() {
  return (
    <>
      <Header />
      <main className="page">
        <h1>研究时间机器</h1>
        <p className="muted small">
          只读回看工作区的事件日志。时间一律按 UTC 显示；点击事件可打开现有页面，
          “查看当时版本”只展示事件时刻已记录的版本元数据。
        </p>
        <TimeMachine />
      </main>
    </>
  );
}
