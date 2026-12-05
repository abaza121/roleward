/**
 * Prefix for queries whose responses belong to one authenticated owner.
 * Appending the resource and its parameters lets the session remove the entire owner's cache.
 * @param ownerId The server-issued owner ID, or null for disabled queries without a session.
 * @returns The shared cache key prefix for this owner.
 */
export function privateQueryKey(ownerId: string | null): readonly ["private", string | null] {
  return ["private", ownerId];
}
