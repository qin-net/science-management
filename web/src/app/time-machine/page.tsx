"use client";

import { PageHead } from "@/components/PageHead";
import { TimeMachine } from "@/components/TimeMachine";

export default function TimeMachinePage() {
  return (
    <>
      <PageHead
        eyebrow="TIMELINE"
        title="研究时间机器"
        description="只读回看工作区的事件日志。时间一律按 UTC 显示；点击事件可打开现有页面，“查看当时版本”只展示事件时刻已记录的版本元数据。"
      />
      <TimeMachine />
    </>
  );
}
