import { useEffect } from "react";

import { useContentGenerationStore } from "../../stores/contentGenerationStore";

const stages: Record<string, string> = { retrieval: "资料检索", spec: "正文生成与校验", elements: "素材生成与校验", render: "章节渲染", publish: "章节发布" };
const statuses: Record<string, string> = { pending: "等待执行", running: "正在执行", completed: "已完成", failed: "执行失败", interrupted: "执行中断", unavailable: "缺少恢复数据" };

export function UnitRecoveryPanel() {
  const task = useContentGenerationStore((state) => state.task);
  const response = useContentGenerationStore((state) => state.unitExecutions);
  const pending = useContentGenerationStore((state) => state.unitOperationPending);
  const error = useContentGenerationStore((state) => state.unitRecoveryError);
  const load = useContentGenerationStore((state) => state.loadUnitExecutions);
  const recover = useContentGenerationStore((state) => state.recoverUnit);
  const resourceRetrying = useContentGenerationStore((state) => state.failedResources.some((resource) => resource.status === "retrying"));
  const chapterContent = task && ["lecture", "slide_deck", "interactive_html"].includes(task.content_type);
  const running = task?.status === "queued" || task?.status === "running";

  useEffect(() => {
    if (!chapterContent) return;
    void load();
    if (running) {
      const timer = window.setInterval(() => void load(), 2000);
      return () => window.clearInterval(timer);
    }
  }, [task?.task_id, task?.status, task?.progress?.execution_attempt, chapterContent, running, load]);

  if (!chapterContent) return null;
  const units = response?.task_id === task.task_id ? response.units : [];
  const busy = pending || running || resourceRetrying;
  return (
    <section className="unit-recovery-panel" aria-label="章节恢复">
      <div className="unit-recovery-heading">
        <strong>章节状态</strong>
        {task.status === "failed" || task.status === "interrupted" ? (
          <button className="link-button" type="button" disabled={busy || !response?.can_finalize}
            title={response?.finalization_blocked_reason ?? undefined} onClick={() => void recover("finalization_retry")}>
            重试最终组装
          </button>
        ) : null}
      </div>
      {units.map((unit) => (
        <div className="unit-recovery-row" key={unit.unit_id}>
          <div>
            <strong>{unit.order}. {unit.title}</strong>
            <p>{statuses[unit.status] ?? unit.status}{unit.next_stage ? ` · ${stages[unit.next_stage] ?? unit.next_stage}` : ""}</p>
            {unit.showing_previous_content ? <p className="unit-recovery-note">当前显示上次成功内容（第 {unit.published_attempt} 次生成）</p> : null}
            {unit.validation_issues.length ? unit.validation_issues.map((issue, index) => <p className="unit-recovery-error" key={index}>
              {issue.severity === "warning" ? "提示" : "错误"}：{issue.message}
              {issue.path ? <small>位置：{issue.path}</small> : null}
              {issue.suggestion ? <small>建议：{issue.suggestion}</small> : null}
            </p>) : unit.errors.map((issue, index) => <p className="unit-recovery-error" key={index}>{stages[issue.stage] ?? issue.stage}：{issue.message}</p>)}
          </div>
          <div className="unit-recovery-actions">
            {unit.status === "failed" || unit.status === "interrupted" ? (
              <button type="button" className="toolbar-button" disabled={busy || !unit.can_retry}
                title={unit.retry_blocked_reason ?? undefined} onClick={() => void recover("unit_retry", unit.unit_id)}>重试失败章节</button>
            ) : null}
            <button type="button" className="link-button" disabled={busy || !unit.can_regenerate}
              title={unit.regenerate_blocked_reason ?? undefined} onClick={() => void recover("unit_regeneration", unit.unit_id)}>重新生成本章</button>
          </div>
        </div>
      ))}
      {error ? <p className="unit-recovery-error" role="alert">{error}</p> : null}
    </section>
  );
}
