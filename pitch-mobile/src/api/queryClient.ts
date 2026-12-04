import { QueryClient } from "@tanstack/react-query";

/** Shared so session teardown (outside React) can wipe cached data too. */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 60_000, retry: 2 },
  },
});
