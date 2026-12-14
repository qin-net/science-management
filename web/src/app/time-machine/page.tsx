"use client";

import { PageHead } from "@/components/PageHead";
import { TimeMachine } from "@/components/TimeMachine";

export default function TimeMachinePage() {
  return (
    <>
      <PageHead
        title="研究时间机器"
        description="只读回看工作区的事件记录，时间按 UTC 显示。“查看当时版本”只显示当时记下的版本信息。"
      />
      <TimeMachine />
    </>
  );
}
