import type { ComponentProps, JSX } from "react";
import Markdown from "react-markdown";
import type { Components, ExtraProps } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import { CitationAnchor } from "./CitationAnchor";
import type { CitationEntry, CitationRecord } from "./CitationAnchor";
import { MermaidFence } from "./MermaidFence";
import styles from "./MarkdownView.module.css";

/**
 * Schemes a link or an image may name.
 *
 * The allowlist is a closed set on purpose: a scheme the browser can turn into code (`javascript:`,
 * `vbscript:`), into a document (`data:`), or into a local file is not normalised, escaped or
 * rewritten — it is removed, so no path in this renderer can produce such a target.
 */
const ALLOWED_URL_SCHEMES: ReadonlySet<string> = new Set(["http", "https", "mailto"]);

/**
 * Leading and trailing controls and spaces, which the URL standard strips before parsing.
 *
 * The class is written as the Unicode `Cc` category plus a space instead of a literal `\x00`-`\x20`
 * range because a literal control character in a pattern is what the `no-control-regex` rule exists
 * to catch; here stripping them is the point, and the category says so without a suppression.
 */
const TRIM_CONTROL_OR_SPACE = /^[\p{Cc}\u0020]+|[\p{Cc}\u0020]+$/gu;

/** Tab and newline characters, which the URL standard removes from anywhere in the input. */
const TAB_OR_NEWLINE = /[\t\n\r]/gu;

/** A control character left between the ends: not a URL the browser reads the way it was written. */
const INNER_CONTROL = /\p{Cc}/u;

/** A leading scheme, matched with the URL standard's own scheme grammar. */
const LEADING_SCHEME = /^([a-zA-Z][a-zA-Z0-9+.-]*):/u;

/** The value every external link carries: no window handle for the opened document, no referrer. */
const REL = "noopener noreferrer";

/** GFM tables, task lists, strikethrough and autolinks; the only Markdown extension the build enables. */
const REMARK_PLUGINS = [remarkGfm];

/**
 * The pipeline every rendered response goes through, in order.
 *
 * `rehypeSanitize` keeps only the elements and attributes of its default GitHub-style allowlist, so
 * an unknown element is dropped instead of passed through and no raw-HTML parser exists in the tree
 * (`rehype-raw` is neither imported nor installed as a path). `rehypeExternalLinkRel` runs after it
 * and only ever *adds* one fixed attribute to an anchor, so nothing the sanitiser removed can come
 * back through it.
 */
const REHYPE_PLUGINS = [rehypeSanitize, rehypeExternalLinkRel];

/** The three elements the renderer substitutes; every other element renders as Markdown produced it. */
const MARKDOWN_COMPONENTS: Components = { pre: MarkdownPre, table: MarkdownTable };

/** Props of the Markdown renderer. */
export type MarkdownViewProps = {
  /** Untrusted Markdown text: model output, fixture text or a later source passage. */
  markdown: string;
  /**
   * Citations the answer declares, in the order the reader sees them.
   *
   * The list is passed in rather than parsed out of `markdown`, so untrusted text cannot invent,
   * hide or renumber a citation: a marker exists because the answer's citation document named it,
   * and it resolves only to a record the caller already holds.
   */
  citations?: readonly CitationEntry[];
  /** Opens the source panel for one resolved citation. */
  onCitationSelect?: (citation: CitationRecord) => void;
};

/**
 * Renders untrusted Markdown through the one sanitised pipeline the application allows.
 *
 * Raw HTML is never parsed: `<script>`, `<iframe>`, an `onerror` attribute or any other element in
 * the source is dropped before rendering, so the browser cannot execute it and cannot inject it as
 * markup. Links and images are restricted by {@link safeUrlTransform}, and the sanitised tree is
 * rendered as React elements, never as an HTML string, so there is no `dangerouslySetInnerHTML` and
 * no second path that could emit markup from response text.
 *
 * Citations render below the body as a labelled list of numeric markers. Known citations are
 * buttons that open the source panel; an unknown one states that its source is unavailable, so the
 * answer never hides a missing piece of evidence.
 * @param props Markdown text, the citations it declares and the citation selection handler.
 * @returns The rendered body and, when any are declared, the citation markers.
 */
export function MarkdownView({
  markdown,
  citations = [],
  onCitationSelect,
}: MarkdownViewProps): JSX.Element {
  return (
    <div className={styles.view}>
      <Markdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        components={MARKDOWN_COMPONENTS}
        urlTransform={safeUrlTransform}
      >
        {markdown}
      </Markdown>
      {citations.length === 0 ? null : (
        <section className={styles.citations} aria-label="Sources cited">
          <ul className={styles.citationList}>
            {citations.map((entry, index) => (
              <li className={styles.citationItem} key={entry.citationId}>
                <CitationAnchor
                  marker={index + 1}
                  citationId={entry.citationId}
                  citation={entry.citation}
                  onSelect={onCitationSelect ?? noSelection}
                />
                {entry.citation === null ? null : (
                  <span className={styles.citationText}>
                    {entry.citation.sourceTitle} — {entry.citation.locator}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

/**
 * Ignores a selection the caller did not ask to handle.
 *
 * The marker stays a real button, so the fallback keeps it in the tab order and keeps its accessible
 * name instead of rendering a control that is silently disabled.
 * @param citation The resolved citation the reader activated.
 * @returns Nothing; this renderer only displays citations.
 */
function noSelection(citation: CitationRecord): void {
  void citation;
}

/**
 * Restricts a link or an image URL to the allowlisted schemes and relative targets.
 *
 * The browser parses a URL before it follows it: it strips leading and trailing C0 controls and
 * spaces, removes every tab and newline anywhere in the input, and only then reads the scheme. The
 * check therefore normalises the same way — a source that writes `java\tscript:` or a leading space
 * must not slip past a literal comparison — and then rejects every scheme outside the allowlist
 * instead of trying to rewrite it.
 * @param url URL as the Markdown source produced it, with character references already decoded.
 * @returns The normalised URL when it is relative or allowed, otherwise `null`, which removes the
 * attribute (`href` or `src`) and leaves the element inert.
 */
function safeUrlTransform(url: string): string | null {
  const normalised = url.replace(TRIM_CONTROL_OR_SPACE, "").replace(TAB_OR_NEWLINE, "");
  if (INNER_CONTROL.test(normalised)) {
    return null;
  }
  const scheme = LEADING_SCHEME.exec(normalised);
  if (scheme === null) {
    return normalised;
  }
  const name = scheme[1]?.toLowerCase() ?? "";
  return ALLOWED_URL_SCHEMES.has(name) ? normalised : null;
}

/**
 * Reports whether a URL points outside the application, which is when `rel` has any effect.
 * @param url URL already accepted by {@link safeUrlTransform}, or absent.
 * @returns True for an absolute `http:` or `https:` URL.
 */
function isExternalUrl(url: string | undefined): boolean {
  return url !== undefined && /^https?:\/\//iu.test(url);
}

/**
 * One node of the sanitised tree, as the link pass needs to see it.
 *
 * The structural type is declared here rather than imported so the pass depends on the shape it
 * reads — a node kind, a tag name, attributes and children — instead of on the tree library.
 */
type SanitisedNode = {
  /** Node kind; the pass walks any node that carries children. */
  type: string;
  /** Tag name of an element node. */
  tagName?: string;
  /** Sanitised attributes of an element node. */
  properties?: Record<string, unknown>;
  /** Child nodes, when the node has any. */
  children?: readonly SanitisedNode[];
};

/**
 * Builds the rehype pass that marks external links as opener-nulling.
 *
 * It runs after `rehype-sanitize`, so it sees only elements the allowlist kept, and it only assigns
 * `rel` on an `a` whose URL is already absolute — it removes no node, rewrites no URL and reads no
 * attribute, so it cannot widen the sanitised allowlist.
 * @returns A transformer that adds `rel` to every external anchor in the tree.
 */
function rehypeExternalLinkRel() {
  return (tree: SanitisedNode): void => {
    addRelToExternalLinks(tree);
  };
}

/**
 * Visits one node and its descendants, adding `rel` to each external anchor.
 * @param node Node to visit.
 * @returns Nothing; the tree is modified in place.
 */
function addRelToExternalLinks(node: SanitisedNode): void {
  const properties = node.properties;
  if (node.type === "element" && node.tagName === "a" && properties !== undefined) {
    const href = typeof properties.href === "string" ? properties.href : undefined;
    if (isExternalUrl(href)) {
      properties.rel = REL;
    }
  }
  for (const child of node.children ?? []) {
    addRelToExternalLinks(child);
  }
}

/**
 * One sanitised `pre` element, as react-markdown passes the node it is rendering.
 *
 * The node is the element after sanitisation, so the fence's `language-mermaid` class is read from a
 * tree the allowlist already approved rather than from the raw source.
 */
type SanitisedPre = NonNullable<ExtraProps["node"]>;

/**
 * Renders one fenced block, substituting the inert diagram fence for a Mermaid block.
 *
 * Every other fence renders as a plain `<pre><code>`: no syntax highlighter, no line numbers and no
 * copy button at this milestone, and the code is escaped text rather than markup. The block is a tab
 * stop because a long line scrolls inside it, and content that only a pointer can scroll is not
 * keyboard reachable.
 * @param props The sanitised block's attributes, children and hast node.
 * @returns The inert diagram fence for a Mermaid block, otherwise the block itself.
 */
function MarkdownPre({
  node,
  children,
  ...rest
}: ComponentProps<"pre"> & ExtraProps): JSX.Element {
  const diagram = mermaidSource(node);
  if (diagram !== null) {
    return <MermaidFence source={diagram} />;
  }
  return (
    <pre {...rest} tabIndex={0}>
      {children}
    </pre>
  );
}

/**
 * Renders one table inside its own horizontal scroll container.
 *
 * A plan's weekly capacity table is published by the server and can be wider than a phone. Left as a
 * bare table it widens the document, so the whole page scrolls sideways and every other control
 * moves out of reach; inside this wrapper only the table scrolls, and the table keeps its own
 * semantics — no role is added to the wrapper, so a screen reader still reaches a real table.
 *
 * The wrapper is a tab stop because it scrolls: content that only a pointer can reveal would
 * otherwise be unreachable by keyboard. It carries no name of its own because the table inside it
 * does; the focus ring is what tells a sighted keyboard user where that stop went.
 * @param props The sanitised table's attributes and children.
 * @returns The table wrapped in a focusable horizontal scroll container.
 */
function MarkdownTable({ children, ...rest }: ComponentProps<"table">): JSX.Element {
  return (
    <div className={styles.tableScroll} tabIndex={0}>
      <table {...rest}>{children}</table>
    </div>
  );
}

/**
 * Reads the fenced source of a Mermaid block.
 * @param node The sanitised `pre` element, when react-markdown passed one.
 * @returns The fenced text when the block's single child is a `language-mermaid` code element,
 * otherwise `null`.
 */
function mermaidSource(node: SanitisedPre | undefined): string | null {
  const child = node?.children[0];
  if (child === undefined || child.type !== "element" || child.tagName !== "code") {
    return null;
  }
  const classNames = child.properties.className;
  if (!Array.isArray(classNames) || !classNames.includes("language-mermaid")) {
    return null;
  }
  return textContent(child);
}

/**
 * Collects the text of a sanitised node and its descendants.
 * @param node Element whose text should be read.
 * @returns Every text descendant of the node, concatenated in document order.
 */
function textContent(node: SanitisedPre): string {
  return node.children
    .map((child) => {
      if (child.type === "text") {
        return child.value;
      }
      if (child.type === "element") {
        return textContent(child);
      }
      return "";
    })
    .join("");
}
