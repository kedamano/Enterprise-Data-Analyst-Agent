import { CheckCircle2, Clock, ListChecks } from "@/components/icons";
import type { AgentEvent, TodoItem } from "@/lib/api";

/** HARNESS/02：取事件流里最新一份非空任务清单。 */
export function latestTodos(events?: AgentEvent[] | null): TodoItem[] {
  if (!events) return [];
  for (let i = events.length - 1; i >= 0; i--) {
    const todos = events[i].todos;
    if (todos && todos.length > 0) return todos;
  }
  return [];
}

export function TodoProgress({ events }: { events?: AgentEvent[] | null }) {
  const todos = latestTodos(events);
  if (todos.length === 0) return null;
  const done = todos.filter((t) => t.status === "completed").length;

  return (
    <div
      className="mb-3 rounded-panel border border-rule bg-paper p-3.5 shadow-[var(--shadow-card)]"
      data-testid="todo-progress"
    >
      <div className="mb-2 flex items-center gap-1.5 text-small font-medium text-ink-2">
        <span className="grid h-6 w-6 place-items-center rounded-control bg-brand-soft text-brand">
          <ListChecks className="h-3.5 w-3.5" />
        </span>
        分析进度
        <span className="ml-auto text-micro font-normal tabular-nums text-ink-3">
          {done}/{todos.length}
        </span>
      </div>
      <div className="mb-2.5 h-1 overflow-hidden rounded-full bg-canvas">
        <div
          className="h-full rounded-full bg-brand transition-all"
          style={{ width: `${todos.length ? (done / todos.length) * 100 : 0}%` }}
        />
      </div>
      <ul className="space-y-1.5">
        {todos.map((todo, idx) => {
          const completed = todo.status === "completed";
          const active = todo.status === "in_progress";
          return (
            <li
              key={`${idx}-${todo.content}`}
              className={`flex items-start gap-2 text-small leading-snug ${
                completed ? "text-ink-3" : active ? "text-ink" : "text-ink-2"
              }`}
            >
              {completed ? (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-verified" />
              ) : (
                <Clock
                  className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${
                    active ? "text-brand" : "text-ink-3"
                  }`}
                />
              )}
              <span className={completed ? "line-through decoration-ink-3/50" : ""}>
                {todo.content}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
