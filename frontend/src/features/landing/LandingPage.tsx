import type { JSX } from "react";
import { Link } from "react-router";
import styles from "./LandingPage.module.css";

/**
 * Public landing page for a visitor who has not signed in.
 *
 * The page is content-first (ADR-016): it states what Roleward does, what it means by evidence, what
 * data it holds, and what it does not claim. It reads nothing — no session, no profile, no journey,
 * no fixture and no API module — so a first visit to `/` issues no request at all, and it carries no
 * brand asset, embed, metric, customer name, certification or hiring prediction, because none of
 * those exist to publish.
 *
 * Structure: one `h1` in the page header, then six labelled sections whose `h2` headings follow it
 * in order. Copy stays short and specific so a visitor understands the product and its limits
 * without the vocabulary of the specification (PRD US-29, §5 rules 6 and 7).
 * @returns The landing page: one `h1`, six sections and both calls to action.
 */
export function LandingPage(): JSX.Element {
  return (
    <article className={styles.page} aria-labelledby="landing-title">
      {/*
       * A plain container, not a `header`: a `header` outside a sectioning element is a `banner`
       * landmark, and the public shell already owns the one banner this page may have.
       */}
      <div className={styles.intro}>
        <h1 id="landing-title" className={styles.title}>
          Roleward
        </h1>
      </div>

      <div className={styles.sections}>
        <section className={styles.section} aria-labelledby="landing-what">
          <h2 id="landing-what" className={styles.heading}>
            What Roleward does
          </h2>
          <p className={styles.lede}>
            Turn a goal — a role you want, a project you are building, or a new stack — into a timed
            learning plan with a weekly time budget. The work you do along the way is recorded as
            evidence, so what you have finished stays apart from what you can show you can do.
          </p>
        </section>

        <section className={styles.section} aria-labelledby="landing-how">
          <h2 id="landing-how" className={styles.heading}>
            How it works
          </h2>
          <ol className={styles.list}>
            <li>State the goal you are working towards.</li>
            <li>Record what you can already do, so the plan starts from where you are.</li>
            <li>Work the path it lays out, within the time you have each week.</li>
            <li>Keep the evidence as you produce it, so your progress stays reviewable.</li>
          </ol>
        </section>

        <section className={styles.section} aria-labelledby="landing-evidence">
          <h2 id="landing-evidence" className={styles.heading}>
            What evidence means here
          </h2>
          <p>
            Completing an activity is not the same as being able to do the work. A skill counts as
            demonstrated only when it is assessed against a published rubric with evidence linked to
            that assessment.
          </p>
          <p>
            A level you report about yourself sets a starting point and a priority. It is never
            evidence, and it never removes a step from the path.
          </p>
        </section>

        <section className={styles.section} aria-labelledby="landing-privacy">
          <h2 id="landing-privacy" className={styles.heading}>
            Privacy position
          </h2>
          <p>
            The product holds an account, a journey, the text you paste in, and your attempts with
            their evidence. This build runs offline on fixtures with synthetic data: there is no
            cloud deployment and no real personal data in it.
          </p>
          <p>
            Deletion controls exist in the workspace, so the data that is stored can be removed from
            the place it is managed.
          </p>
        </section>

        <section className={styles.section} aria-labelledby="landing-limits">
          <h2 id="landing-limits" className={styles.heading}>
            Limitations
          </h2>
          <ul className={styles.list}>
            <li>No cloud deployment: this build runs on a local machine.</li>
            <li>No real personal data belongs in this build; the fixtures are synthetic.</li>
            <li>No prediction of whether you will be hired.</li>
            <li>No certification is issued, and nothing here is an accredited qualification.</li>
            <li>
              Coverage reaches only the reviewed source corpus behind a suggestion; work outside
              that corpus is not covered.
            </li>
            <li>Some research modes are limited, and a coverage gap is reported rather than filled.</li>
          </ul>
        </section>

        <section className={styles.section} aria-labelledby="landing-start">
          <h2 id="landing-start" className={styles.heading}>
            Get started
          </h2>
          <p className={styles.actions}>
            <Link className={styles.primaryAction} to="/signin">
              Sign in
            </Link>
            <Link className={styles.secondaryAction} to="/register">
              Create an account
            </Link>
          </p>
        </section>
      </div>
    </article>
  );
}
