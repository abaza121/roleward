import type { JSX } from "react";
import styles from "./App.module.css";

/**
 * Placeholder shell for the Roleward foundation build.
 *
 * This component only establishes the page landmarks the shell will keep: one
 * banner, one main landmark and exactly one top-level heading. Routing,
 * providers, the navigation rail and safe Markdown rendering are later I0
 * work; the copy deliberately states that no analysis exists yet.
 *
 * @returns A semantic page skeleton with honest foundation-build copy.
 */
export function App(): JSX.Element {
  return (
    <div className={styles.app}>
      <header className={styles.header}>
        <p className={styles.wordmark}>Roleward</p>
        <p className={styles.buildBadge}>Foundation build</p>
      </header>
      <main className={styles.main}>
        <h1>Roleward foundation build</h1>
        <p className={styles.lede}>
          This build contains no analysis yet. It proves that the web workspace
          builds, typechecks, lints and tests; the journey shell, safe Markdown
          rendering and the typed API client arrive in later I0 tasks.
        </p>
      </main>
    </div>
  );
}
