import { useCallback, useEffect, useState } from "react";
import { AlertCircle, Package, Plus, RefreshCw, Sparkles, Trash2 } from "@/components/icons";
import {
  deletePlugin,
  fetchPlugins,
  installPlugin,
  invokePlugin,
  togglePlugin,
  type PluginManifest,
} from "@/lib/api";

const TYPE_LABEL: Record<string, string> = {
  datasource: "数据源",
  skill: "技能",
  semantic: "口径",
  chart: "图表",
  tool: "工具",
};

export function PluginsView() {
  const [plugins, setPlugins] = useState<PluginManifest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string>("");
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [type, setType] = useState("skill");
  const [entry, setEntry] = useState("");
  const [description, setDescription] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchPlugins();
      setPlugins(res.plugins);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载插件失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      await load();
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "操作失败");
    }
  };

  const install = async () => {
    if (!id.trim() || !name.trim() || !entry.trim()) return;
    await act(async () => {
      await installPlugin({
        id: id.trim(),
        name: name.trim(),
        type,
        entry: entry.trim(),
        description: description.trim(),
      });
      setId("");
      setName("");
      setEntry("");
      setDescription("");
    });
  };

  const invoke = async (plugin: PluginManifest) => {
    try {
      const res = await invokePlugin(plugin.id, { question: "营收下降" });
      setResult(JSON.stringify(res, null, 2));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "调用插件失败");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-paper">
      <div className="da-page-header">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-control bg-brand-soft text-brand">
          <Package className="h-4 w-4" />
        </span>
        <h1>分析插件</h1>
        <span className="hidden text-small text-ink-3 sm:inline">
          Plugin manifest：数据源连接器、行业口径包、诊断/预测 Skill 与图表模板
        </span>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => void load()}
            className="grid h-9 w-9 place-items-center rounded-control border border-rule bg-paper text-ink-3 transition hover:border-brand-border hover:bg-brand-soft hover:text-brand-hover"
            title="刷新"
            aria-label="刷新插件"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="da-page max-w-[1200px]">
          {error && (
            <div className="mb-4 flex items-center gap-2 rounded-panel border border-danger/25 bg-danger-soft px-4 py-3 text-small text-danger">
              <AlertCircle className="h-4 w-4 shrink-0" /> {error}
            </div>
          )}

          <div className="mb-4 rounded-panel border border-brand-border bg-brand-soft/30 p-4">
            <h2 className="text-small font-semibold text-ink">安装本地插件</h2>
            <div className="mt-2 grid gap-2 md:grid-cols-5">
              <input
                value={id}
                onChange={(e) => setId(e.target.value)}
                placeholder="插件 id，例如 retail-pack"
                aria-label="插件 id"
                className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
              />
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="插件名称"
                aria-label="插件名称"
                className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
              />
              <select
                value={type}
                onChange={(e) => setType(e.target.value)}
                aria-label="插件类型"
                className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
              >
                {Object.entries(TYPE_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>{v}</option>
                ))}
              </select>
              <input
                value={entry}
                onChange={(e) => setEntry(e.target.value)}
                placeholder="入口，例如 builtin:retail"
                aria-label="插件入口"
                className="h-9 rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
              />
              <button
                type="button"
                onClick={() => void install()}
                disabled={!id.trim() || !name.trim() || !entry.trim()}
                className="da-brand-btn inline-flex h-9 items-center justify-center gap-1.5 px-3.5 text-small font-medium disabled:opacity-50"
              >
                <Plus className="h-4 w-4" /> 安装
              </button>
            </div>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="描述（可选）"
              aria-label="插件描述"
              className="mt-2 h-9 w-full rounded-control border border-rule bg-paper px-2.5 text-small outline-none focus:border-brand"
            />
          </div>

          <div className="grid gap-3 md:grid-cols-2">
            {plugins.map((plugin) => (
              <div key={plugin.id} className="rounded-panel border border-rule bg-paper p-4 shadow-[var(--shadow-card)]">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-small font-semibold text-ink">{plugin.name}</h3>
                      <span className="rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-3">
                        {TYPE_LABEL[plugin.type] ?? plugin.type}
                      </span>
                      <span className="rounded-full border border-rule bg-canvas px-2 py-0.5 text-micro text-ink-3">
                        {plugin.source === "builtin" ? "内置" : "本地"}
                      </span>
                    </div>
                    <p className="mt-1 text-micro text-ink-3">{plugin.id} · v{plugin.version}</p>
                  </div>
                  <span className={`rounded-full border px-2 py-0.5 text-micro font-medium ${
                    plugin.enabled
                      ? "border-verified/30 bg-verified-soft text-verified"
                      : "border-rule bg-canvas text-ink-3"
                  }`}>
                    {plugin.enabled ? "已启用" : "已停用"}
                  </span>
                </div>
                {plugin.description && <p className="mt-2 text-small text-ink-2">{plugin.description}</p>}
                {plugin.permissions.length > 0 && (
                  <p className="mt-2 font-mono text-micro text-ink-3">权限：{plugin.permissions.join(", ")}</p>
                )}
                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-rule pt-3">
                  <button
                    type="button"
                    onClick={() => void act(() => togglePlugin(plugin.id, !plugin.enabled))}
                    className="da-btn-secondary h-8 px-2.5 text-micro"
                  >
                    {plugin.enabled ? "停用" : "启用"}
                  </button>
                  {plugin.type === "skill" && plugin.enabled && (
                    <button
                      type="button"
                      onClick={() => void invoke(plugin)}
                      className="da-brand-btn inline-flex h-8 items-center gap-1 px-2.5 text-micro font-medium"
                    >
                      <Sparkles className="h-3 w-3" /> 试运行
                    </button>
                  )}
                  {plugin.source === "local" && (
                    <button
                      type="button"
                      onClick={() => void act(() => deletePlugin(plugin.id))}
                      aria-label={`卸载插件 ${plugin.name}`}
                      className="ml-auto grid h-8 w-8 place-items-center rounded-control text-ink-3 hover:bg-danger-soft hover:text-danger"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>

          {result && (
            <div className="mt-4 rounded-panel border border-rule bg-canvas/40 p-4">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-small font-semibold text-ink">插件返回</h2>
                <button type="button" onClick={() => setResult("")} className="text-micro text-ink-3 hover:text-ink">
                  关闭
                </button>
              </div>
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap font-mono text-micro leading-relaxed text-ink-2">
                {result}
              </pre>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
