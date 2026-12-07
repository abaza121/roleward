import type { JSX } from "react";
import { Link } from "react-router";
import { AccountData } from "./AccountData";
import { JourneyData } from "./JourneyData";
import styles from "./SettingsDataPage.module.css";

/**
 * Data and privacy page: the facts and controls a reader needs first, then the disclosures behind
 * them.
 *
 * The page is deliberately static. It reads nothing from the API, holds no state and reaches no
 * provider, so the disclosure cannot drift with a server response and still renders when the API is
 * down. The opening summary states the four high-impact facts — what is stored, what is backed up,
 * what is not deleted and what is measured — and links straight to the controls, because a reader
 * deciding whether to enter anything should not have to read the build description to find them.
 * The five disclosure sections follow: they are the wording the owner sign-off covers, and the
 * privacy copy is frozen and asserted character-for-character by the component test.
 *
 * The controls themselves live in two regions mounted below this page: `AccountData` holds account
 * deletion and `JourneyData` holds journey and source deletion. The summary's in-page links resolve
 * to those regions, and its route links reach the notebook's source selection and the journey
 * export in the workspace. Both deletion regions keep their own typed confirmations, refusals and
 * receipts; this page never duplicates a control or claims a consequence the confirmation cannot
 * show.
 *
 * Nothing here is a legal claim. Every material statement is traced to this build in the component
 * test, the live transport is described as opt-in rather than absent, the three retention windows
 * are described as implemented but unscheduled, and the telemetry paragraph restates the sink's own
 * per-event allowlist.
 * @returns The facts-and-controls summary, the five disclosures and the two deletion regions.
 */
export function SettingsDataPage(): JSX.Element {
  return (
    <>
      <section className={styles.page} aria-labelledby="data-title">
        <h1 id="data-title">Data and privacy</h1>
        <p className={styles.lede}>
          This page describes what this alpha does with data today. It is a description of the build,
          not a policy, and it names the controls that do not exist yet instead of implying them.
        </p>
        <p className={styles.notice}>
          <strong>No real personal data yet.</strong> Do not enter a real CV, a real job advert or
          anything about a real person. Account deletion, deleting one journey and deleting one
          source exist; the journey export exists as well.
        </p>

        <section className={styles.summary} aria-labelledby="summary-title">
          <p className={styles.summaryTitle} id="summary-title">
            The four facts that matter most
          </p>
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>What is stored</dt>
              <dd className={styles.factValue}>
                Your account and session, your one journey and the goal, path and plan derived from
                it, the private job and CV text you submit, the source packs, snapshots and passages
                a notebook cites, your lessons and tutor sessions, your attempts, evaluations and
                reviews, the evidence and skill projections derived from them, and the deletion
                receipts.
              </dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>What is backed up</dt>
              <dd className={styles.factValue}>
                An operator can copy the whole SQLite file with the documented backup command. The
                copy is a separate SQLite file in the backup directory under the storage path, and
                the server makes no backup on its own.
              </dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>What is not deleted</dt>
              <dd className={styles.factValue}>
                Nothing is deleted on a timer. A backup copy survives account deletion until it is
                older than 14 days and an operator runs the purge, or the operator removes the file
                by hand; the request log, telemetry event files and sources stored outside a journey
                are outside the deletion controls.
              </dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>What is measured</dt>
              <dd className={styles.factValue}>
                Request log lines record the method, the path, the response status and the duration.
                Telemetry is off unless an operator turns local mode on, and then one closed,
                per-event line is appended to a JSONL file on the server. Nothing is sent to a remote
                analytics service.
              </dd>
            </div>
          </dl>
          <p className={styles.summaryTitle}>Go straight to a control</p>
          <ul className={styles.list}>
            <li>
              <a className={`${styles.link} ${styles.jump}`} href="#account-deletion">
                Account deletion control
              </a>
            </li>
            <li>
              <a className={`${styles.link} ${styles.jump}`} href="#journey-deletion">
                Journey and source deletion control
              </a>
            </li>
            <li>
              <Link className={`${styles.link} ${styles.jump}`} to="/app/journey/notebook">
                Notebook source selection
              </Link>
            </li>
            <li>
              <Link className={`${styles.link} ${styles.jump}`} to="/app/journey/export">
                Journey export
              </Link>
            </li>
          </ul>
        </section>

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
                derived from them, and its status. A journey&rsquo;s approved plan version can be
                exported as a Markdown note; deleting one journey, and deleting one source of it,
                are both available from the controls below.
              </li>
              <li>
                Request log lines on the server: a request identifier, the method, the path, the
                response status and how long it took. Request bodies, headers, query strings and tokens
                are not logged.
              </li>
              <li>
                Telemetry is off by default, and with it off no event file is created. When an operator
                turns local mode on, the server appends one JSON object per line to{" "}
                <code>{"<storage path>/telemetry/events-YYYY-MM-DD.jsonl"}</code>. Each line carries the
                event name, the UTC time, the request identifier and one closed, per-event allowlist
                of fields: a request event carries the method, the matched route template, the
                response status and the duration; an account or journey event carries the route
                template and the response status; an operation event adds the registered operation
                name, and the retrieval event adds a bounded count. A request failure and a budget
                refusal add the typed error code, and a field outside the event&rsquo;s own row is
                refused. It holds no email address, password, token, CSRF value, journey identifier,
                title, query string, request body or response body.
              </li>
              <li>
                The engine tables for versioned records, the event journal, operation runs and replay
                keys exist in the database. Creating or replacing a journey writes the journey record,
                the operation run that committed it and the replay key that makes a retry repeat the
                same result; the event journal holds only synthetic rows from a developer verification
                command. The mounted routes also commit five families of content: the analysis inputs
                a journey was built from, its plan and path, its notebook lessons and tutor sessions,
                its assessment attempts and evaluations, and the source packs and snapshots the
                notebook cites. Evidence is minted only by an accepted evaluation, and no route writes
                an evidence record on its own.
              </li>
            </ul>
            <p>
              Nothing else is stored. Besides those records, the database holds the private job and
              CV text you submit, the source packs, snapshots and the passages cut from them, your
              attempts, evaluations and reviews, and the evidence and skill projections derived from
              them. Only synthetic content may be entered until the sign-off checklist&rsquo;s D-3…D-7
              items are answered, so a real person&rsquo;s data must not enter any of those families
              before then.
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
              A live OpenAI-compatible transport exists behind an explicit operator mode. Fixture mode
              is the default, CI never sets live, and no configuration in this repository&rsquo;s tests
              can call a provider.
            </p>
            <p>
              When an operator turns live mode on, the job advert, CV and prompt text of a request are
              sent to that OpenAI-compatible provider. The provider address and model are operator
              settings, and the API key stays on the server.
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
              All three windows are implemented as one operator-run command rather than a scheduled
              job. An operator can run <code>purge-retention</code> once to apply the three retention
              windows; nothing schedules it, so nothing is deleted on a timer. Until that run,
              journey content stays in the SQLite file and a backup stays in its directory.
            </p>
            <p>
              Telemetry is off by default. When local mode is on, the 30-day value is implemented as a{" "}
              <code>purge_expired</code> helper that <code>purge-retention</code> calls, but no
              scheduler calls it, so event files stay until an operator runs the command or removes
              them. The 30-day value is provisional pending legal review.
            </p>
          </div>
        </section>

        <section className={styles.panel} aria-labelledby="controls-title">
          <h2 className={styles.panelTitle} id="controls-title">
            Export and deletion controls
          </h2>
          <div className={styles.body}>
            <p>
              Export exists for a journey. The journey workspace renders an approved plan version as
              one Markdown note for import into Obsidian; the note carries the plan&rsquo;s own
              sections and lists its sources by metadata only, so no passage text or private source
              leaves the build through it.
            </p>
            <p>
              Deletion exists for the account. The account deletion control removes every journey of
              this account and the data derived from it, the account record and its sessions, and it
              keeps one hashed receipt that states what was removed and when. It asks you to type the
              account&rsquo;s email address, and it refuses a confirmation that is out of date.{" "}
              <a className={`${styles.link} ${styles.jump}`} href="#account-deletion">
                Go to the account deletion control
              </a>
              .
            </p>
            <p>
              Deleting one journey is available. The journey danger zone below removes the journey,
              its goal, its learning path and everything derived from them, and it keeps your skill
              profile, because the profile belongs to your account rather than to one journey. It
              asks you to type the journey title and it refuses a confirmation that is out of date.{" "}
              <a className={`${styles.link} ${styles.jump}`} href="#journey-deletion">
                Go to the journey deletion control
              </a>
              .
            </p>
            <p>
              Deleting one source of a journey is also available there. It removes that source&rsquo;s
              stored text, the passages cut from it and their search index rows, so a citation that
              quoted one of those passages becomes unavailable; what you proved in an attempt or an
              evaluation is not removed.
            </p>
          </div>
        </section>

        <section className={styles.panel} aria-labelledby="removal-title">
          <h2 className={styles.panelTitle} id="removal-title">
            Asking for removal today
          </h2>
          <div className={styles.body}>
            <p>
              For your own account, use the account deletion control. It removes every journey, the
              account and its sessions in one transaction, and it shows the receipt the server
              returned: one count per stored family, the time of the deletion and the receipt&rsquo;s
              hash. If you cannot use that control, send a written request to the operator who runs this
              build and name the email address of the account.
            </p>
            <p>
              An operator can still remove data by hand from the SQLite file. For a backup the
              operator takes with the documented backup command, that manual route is what remains
              while the copy is inside the 14-day window: <code>purge-retention</code> removes a
              backup file older than the window when an operator runs it, and nothing schedules that
              run. A backup is a separate copy: deleting the account does not remove it, so the
              operator has to remove it.
            </p>
            <p>
              The account deletion is a feature of this build. Removing a backup, or any copy the
              server no longer holds, remains an arrangement with the operator and depends on access
              to the machine and its copies.
            </p>
          </div>
        </section>
      </section>
      <JourneyData />
      <AccountData />
    </>
  );
}
