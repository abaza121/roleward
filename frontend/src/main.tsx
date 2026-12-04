import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app/App";

/*
 * Browser entry point: one mount, one application root.
 *
 * `App` owns the query provider and the browser router, so this module stays the only place that
 * touches the DOM directly. The explicit check below turns a broken `index.html` into a readable
 * error instead of a silent blank page; no fallback markup is injected, because the shell's own
 * route table is the only thing allowed to render there.
 */
const container = document.getElementById("root");

if (container === null) {
  throw new Error('The root element "#root" is missing from index.html.');
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
