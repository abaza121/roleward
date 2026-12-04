import { render } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { AppProviders } from "../app/providers";
import { APP_ROUTES } from "../app/routes";
import { SessionProvider } from "../features/auth/SessionProvider";

/** The router type a test may drive to visit another address without a fresh mount. */
export type TestRouter = ReturnType<typeof createMemoryRouter>;

/**
 * Mounts the real route table on a memory history at one address.
 *
 * Only the address differs from what `main.tsx` mounts: the same provider order, the same routes and
 * the same layout wrap the page, so a test that passes here exercises the shell's session provider
 * and route guards rather than one page in isolation.
 * @param path Address to render, for example `/journey`.
 * @returns The router, so a test can navigate without remounting the application.
 */
export function renderRoute(path: string): TestRouter {
  const router = createMemoryRouter(APP_ROUTES, { initialEntries: [path] });
  render(
    <AppProviders>
      <SessionProvider>
        <RouterProvider router={router} />
      </SessionProvider>
    </AppProviders>,
  );
  return router;
}
