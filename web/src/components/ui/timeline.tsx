"use client";
import { motion } from "motion/react";
import React from "react";

export type TimelineTone = "idle" | "active" | "success" | "warn" | "error";

interface TimelineEntry {
  title: string;
  content: React.ReactNode;
  /** 状态色调（控制左侧状态点与标题配色）。默认 idle（中性灰）。 */
  tone?: TimelineTone;
  /** 左侧动作图标（工具节点）。 */
  icon?: React.ReactNode;
  /** 右侧耗时（如 1.23s）。 */
  duration?: string;
}

const TONE_DOT: Record<TimelineTone, string> = {
  idle: "bg-rule-strong",
  active: "bg-brand animate-pulse",
  success: "bg-verified",
  warn: "bg-attention",
  error: "bg-danger",
};

/** 标题配色：已完成用中性灰，仅「进行中 / 告警 / 失败」上色，避免整条轴过于花哨。 */
const TONE_TITLE: Record<TimelineTone, string> = {
  idle: "text-ink-3",
  active: "text-brand font-medium",
  success: "text-ink-2",
  warn: "text-attention font-medium",
  error: "text-danger font-medium",
};

/**
 * 扁平活动流（ACT-STREAM/01）。
 *
 * 此前是「两列 sticky 时间轴 + 滚动光束」，视觉上像一张流程图：
 * 左侧标题吸顶、右侧内容独立成卡，信息被割裂成两半。
 *
 * 现在改成**单列连续活动流**——每行一个事件，图标 + 状态 + 耗时 + 摘要，
 * 与 Codex / WorkBuddy 的执行日志一致：
 * - 一眼看到"做过什么"，而不是"谁在左边谁在右边"；
 * - 新事件从下方淡入（`motion.li`），天然表达"正在往下长"；
 * - 不再需要滚动光束（那是页面级滚动装置，与单条消息内的活动流不匹配）。
 */
export const Timeline = ({ data }: { data: TimelineEntry[] }) => {
  return (
    <div className="w-full">
      <ol className="flex flex-col">
        {data.map((item, index) => {
          const tone: TimelineTone = item.tone ?? "idle";
          const last = index === data.length - 1;
          return (
            <motion.li
              key={index}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.22, ease: "easeOut" }}
              className="relative flex gap-2.5 pb-1.5"
            >
              {/* 状态点列：点 + 连接线，连接线随最后一行结束 */}
              <div className="relative flex w-4 shrink-0 justify-center">
                <span
                  className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${TONE_DOT[tone]}`}
                  aria-hidden
                />
                {!last && (
                  <span
                    className="absolute top-4 bottom-0 w-px bg-rule"
                    aria-hidden
                  />
                )}
              </div>

              {/* 动作图标（仅工具节点有） */}
              <div className="flex w-4 shrink-0 justify-center pt-0.5">
                {item.icon}
              </div>

              {/* 内容列 */}
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span
                    className={`truncate text-small leading-snug ${TONE_TITLE[tone]}`}
                  >
                    {item.title}
                  </span>
                  {item.duration && (
                    <span className="ml-auto shrink-0 text-small text-ink-3 tabular-nums">
                      {item.duration}
                    </span>
                  )}
                </div>
                {item.content}
              </div>
            </motion.li>
          );
        })}
      </ol>
    </div>
  );
};
