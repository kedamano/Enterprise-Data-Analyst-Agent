import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// 自托管 Inter（拉丁 + 数字），几何无衬线，贴近 OpenAgent 的字体气质。
// 中文字形由系统字体承担，见 index.css 的 --font-sans 栈。
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";

import "./index.css";
import App from "./App.tsx";
import { ErrorBoundary } from "./components/ErrorBoundary.tsx";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
