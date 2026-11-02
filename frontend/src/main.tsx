import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { setLang } from "./i18n";
import "./styles/base.css";
import { applyTheme } from "./theme";

setLang("ar");
applyTheme("system");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
