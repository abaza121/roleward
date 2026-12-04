import type { JSX } from "react";
import { RouterProvider, createBrowserRouter } from "react-router";
import { AppProviders } from "./providers";
import { APP_ROUTES } from "./routes";

/**
 * The router the document mounts.
 *
 * It is created once, outside the component, because a router built during render would reset its
 * history, error state and in-flight navigations on every re-render. The route table itself lives
 * in `routes.tsx`, so a test can mount the same table on a memory history.
 */
const appRouter = createBrowserRouter(APP_ROUTES);

/**
 * Application root: the client providers and the route tree.
 *
 * It renders no content of its own. The layout route supplies the landmarks, the skip link and the
 * metadata badges, and each child route supplies exactly one top-level heading.
 * @returns The provider stack around the router.
 */
export function App(): JSX.Element {
  return (
    <AppProviders>
      <RouterProvider router={appRouter} />
    </AppProviders>
  );
}
