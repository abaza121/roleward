import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import type { JSX, ReactNode } from "react";

/**
 * How long a successful read stays fresh before React Query fetches it again.
 *
 * Build metadata and frozen fixture hashes change only with a deployment, so a short window keeps
 * navigation between the two routes from repeating the request without pinning stale values for a
 * long session.
 */
const STALE_TIME_MS = 30_000;

/**
 * Builds the query client the shell runs on.
 *
 * Reads are not retried automatically. Every panel that can fail offers an explicit retry instead,
 * so a failure is visible to the learner rather than hidden behind repeated attempts, and a test
 * never has to wait out a retry timer. Window focus does not refetch: nothing in this build needs
 * to re-synchronise while the tab is in the background.
 * @returns A query client with the shell's defaults.
 */
function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        staleTime: STALE_TIME_MS,
        refetchOnWindowFocus: false,
      },
    },
  });
}

/** Props of the shell's provider stack. */
export type AppProvidersProps = {
  /** The tree every provider wraps: the router and each route element it renders. */
  children: ReactNode;
};

/**
 * Provides the query cache the shell runs on.
 *
 * One `QueryClient` is created per mounted application and kept in state, so a re-render cannot
 * split the cache between two providers. The session provider is composed by the application root
 * instead, because it reads the session route on mount: a page that does not need a session can be
 * rendered with this provider alone, and the session read happens only where the shell exists. The
 * route-level error boundary is not installed here either: it belongs to the route table, where
 * React Router can replace only the failing route and keep the shell's landmarks and skip link
 * rendered.
 * @param props Children to render inside the provider.
 * @returns The provider element tree.
 */
export function AppProviders({ children }: AppProvidersProps): JSX.Element {
  const [queryClient] = useState(createQueryClient);

  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}
