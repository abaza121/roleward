import type { JSX } from "react";
import styles from "./SettingsDataPage.module.css";

/**
 * Data and privacy page: a static description of what this build stores, what it sends, what it
 * keeps and which controls do not exist yet.
 *
 * The page is deliberately static. It reads nothing from the API, holds no state and reaches no
 * provider, so the disclosure cannot drift with a server response and still renders when the API is
 * down. Its five sections are the disclosures the owner sign-off covers, and every sentence is
 * written for this commit: a capability that does not exist is named as missing rather than
 * described as if it worked. Nothing here is a legal claim, and the page never offers a control it
 * cannot honour. The telemetry bullet restates the sink's own allowlist, because local mode writes
 * that file today, and the retention paragraph separates the 30-day helper from a scheduled job
 * that does not exist.
 * @returns The data and privacy page.
 */
export function SettingsDataPage(): JSX.Element {
  return (
    <section className={styles.page} aria-labelledby="data-title">
      <h1 id="data-title">Data and privacy</h1>
      <p className={styles.lede}>
        This page describes what this alpha does with data today. It is a description of the build,
        not a policy, and it names the controls that do not exist yet instead of implying them.
      </p>
      <p className={styles.notice}>
        <strong>No real personal data yet.</strong> Do not enter a real CV, a real job advert or
        anything about a real person. The export and deletion controls that would let you take data
        back or remove it are not built.
      </p>

      <section className={styles.panel} aria-labelledby="stored-title">
        <h2 className={styles.panelTitle} id="stored-title">
          What this build stores
        </h2>
        <div className={styles.body}>
          <p>
            The application keeps its data in a local SQLite file on the machine that runs the
            server. The operator chooses the path with a server-side operator setting; the default in
            this repository is <code>data/roleward.sqlite3</code>.
          </p>
          <ul className={styles.list}>
            <li>
              Your sign-in account: the email address you registered, a hash of your password rather
              than the password, an owner identifier and the time the account was created.
            </li>
            <li>
              Your session: a hash of the session cookie token rather than the token itself, a CSRF
              token, the times the session was issued and expires, and the account it belongs to.
              Signing out deletes it.
            </li>
            <li>
              Your journey: a signed-in learner can create the account&rsquo;s one active journey and
              resume it later. This build stores its title, its mode, its start date with either a
              duration in weeks or a target date, the weekly hours declared and the weekly capacity
              derived from them, and its status. Export and deletion of a journey do not exist.
            </li>
            <li>
              Request log lines on the server: a request identifier, the method, the path, the
              response status and how long it took. Request bodies, headers, query strings and tokens
              are not logged.
            </li>
            <li>
              Telemetry is off by default, and with it off no event file is created. When an operator
              turns local mode on, the server appends one JSON object per line to{" "}
              <code>{"<storage path>/telemetry/events-YYYY-MM-DD.jsonl"}</code>. A line holds only the
              event name, the UTC time, the request identifier, the method, the matched route
              template, the response status, the duration and, on a failure, the typed error code. It
              holds no email address, password, token, CSRF value, journey identifier, title, query
              string, request body or response body.
            </li>
            <li>
              The engine tables for versioned records, the event journal, operation runs and replay
              keys exist in the database. Creating or replacing a journey writes the journey record,
              the operation run that committed it and the replay key that makes a retry repeat the
              same result; the event journal holds only synthetic rows from a developer verification
              command, and no route writes analysis, plan, lesson, source or assessment content yet.
            </li>
          </ul>
          <p>
            Nothing else is stored. This build holds no CV, job advert, source pack, assessment or
            evidence record, and no running server writes a table that would hold one.
          </p>
        </div>
      </section>

      <section className={styles.panel} aria-labelledby="provider-title">
        <h2 className={styles.panelTitle} id="provider-title">
          Model providers and your content
        </h2>
        <div className={styles.body}>
          <p>
            This build runs in fixture mode by default, and fixture mode makes no call to a model
            provider. The answer on the contracts preview comes from a frozen synthetic file in this
            repository.
          </p>
          <p>
            The server settings already accept a live mode, but this build contains no live
            transport, so no configuration can send a request to a provider today.
          </p>
          <p>
            Live mode is a future condition, not a current capability. If a later build adds a live
            transport and an operator configures it, the job advert, CV and prompt text of a request
            would be sent to that OpenAI-compatible provider. The provider address and model are
            operator settings, and the API key stays on the server.
          </p>
          <p>
            No provider retention is assumed. Nothing here relies on a provider deleting what it
            receives, and the provider&rsquo;s terms are an open item on the operator&rsquo;s sign-off
            checklist.
          </p>
        </div>
      </section>

      <section className={styles.panel} aria-labelledby="retention-title">
        <h2 className={styles.panelTitle} id="retention-title">
          How long data is kept
        </h2>
        <div className={styles.body}>
          <p>
            The retention defaults are 90 days, 30 days and 14 days. All three are provisional pending
            legal review and are not approved policy.
          </p>
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Journey content</dt>
              <dd className={styles.factValue}>90 days after the last activity</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Telemetry</dt>
              <dd className={styles.factValue}>30 days</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Backups</dt>
              <dd className={styles.factValue}>14 days</dd>
            </div>
          </dl>
          <p>
            No purge job exists yet. Nothing is deleted on a timer today, so these numbers are
            obligations that still have to be implemented, not behaviour you can rely on. Until that
            job exists, data stays in the SQLite file or a backup until an operator removes it.
          </p>
          <p>
            Telemetry is off by default. When local mode is on, the 30-day value is implemented as a{" "}
            <code>purge_expired</code> helper, but no scheduler calls it, so event files stay until an
            operator removes them. The 30-day value is provisional pending legal review.
          </p>
        </div>
      </section>

      <section className={styles.panel} aria-labelledby="controls-title">
        <h2 className={styles.panelTitle} id="controls-title">
          Export and deletion are not available yet
        </h2>
        <div className={styles.body}>
          <p>
            Export is not available. There is no download of your account, your journey or anything
            else this build stores.
          </p>
          <p>
            Deletion is not available. There is no delete button, no account deletion and no way to
            remove a journey from the interface.
          </p>
          <p>
            The deletion and export controls are planned for a later milestone and must be verified
            before real data is accepted. Because they do not exist, this build does not accept real
            personal data.
          </p>
        </div>
      </section>

      <section className={styles.panel} aria-labelledby="removal-title">
        <h2 className={styles.panelTitle} id="removal-title">
          Asking for removal today
        </h2>
        <div className={styles.body}>
          <p>
            There is no automated control, so removal is a manual arrangement for this alpha. Send a
            written request to the operator who runs this build and name the email address of the
            account.
          </p>
          <p>
            The operator removes the account, its owner record, its session records and any journey
            records by hand from the SQLite file, and confirms in writing what was removed. A backup
            taken with the documented backup command is a separate copy and has to be removed the
            same way.
          </p>
          <p>
            This is an arrangement with the operator, not a feature of this build. It depends on the
            operator having access to the machine and its copies, and it is the only removal route
            until the deletion controls exist.
          </p>
        </div>
      </section>
    </section>
  );
}
