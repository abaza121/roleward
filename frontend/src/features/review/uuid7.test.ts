import { afterEach, describe, expect, it, vi } from "vitest";
import { uuid7 } from "./uuid7";

/**
 * Unit tests for the version 7 identifier the review page mints for the first profile it creates.
 *
 * The assertions pin the three properties the contract depends on: the shape its `profile:` grammar
 * accepts, including the version and variant nibbles; the timestamp ordering that makes the layout
 * worth having, together with the random bits that keep two mints in one millisecond distinct; and
 * the sources the helper may read, which are the clock and `crypto.getRandomValues` alone. Nothing
 * here renders a component or answers a request, so a failure names the identifier itself rather
 * than a page.
 */

/** Pattern the contract publishes for a `profile:<uuid7>` record, from `backend/.../ids.py`. */
const PROFILE_ID_PATTERN =
  /^profile:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** The same layout without the type prefix, which is what the helper itself returns. */
const UUID7_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** Index of the version nibble in the hyphenated form: the first digit of the third group. */
const VERSION_INDEX = 14;

/** Index of the variant's high bits in the hyphenated form: the first digit of the fourth group. */
const VARIANT_INDEX = 19;

/** The four hex digits the variant's leading bits allow for the `0b10` variant. */
const VARIANT_DIGITS = "89ab";

/** Number of mints one uniqueness assertion makes within a single millisecond. */
const SAME_MILLISECOND_MINTS = 2000;

/** A synthetic clock reading inside the 48-bit field, used for the ordering assertions. */
const EARLIER_CLOCK = 0x0190f3a01580;

/** One millisecond later than `EARLIER_CLOCK`. */
const LATER_CLOCK = EARLIER_CLOCK + 1;

/**
 * Decodes the 48-bit timestamp a UUIDv7 carries in its first six octets.
 * @param identifier Hyphenated UUID whose leading twelve hex digits are the clock.
 * @returns The millisecond reading the identifier stamps.
 */
function timestampOf(identifier: string): number {
  return Number.parseInt(identifier.replaceAll("-", "").slice(0, 12), 16);
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("uuid7", () => {
  it("produces an identifier the contract's profile grammar accepts", () => {
    // Act: mint a profile identifier exactly as the page composes it.
    const identifier = uuid7();

    // Assert: the grammar's prefix and the whole 36-character layout both hold.
    expect(identifier).toMatch(UUID7_PATTERN);
    expect(`profile:${identifier}`).toMatch(PROFILE_ID_PATTERN);
    expect(identifier).toHaveLength(36);
    expect(identifier.toLowerCase()).toBe(identifier);
  });

  it("carries the version nibble 7 and one of the four variant digits", () => {
    // Act: mint a handful of identifiers, so the assertion is not about one lucky mint.
    const identifiers = Array.from({ length: 64 }, () => uuid7());

    // Assert: the 13th hex digit is the version and the 17th states the `0b10` variant.
    for (const identifier of identifiers) {
      expect(identifier.charAt(VERSION_INDEX)).toBe("7");
      expect(VARIANT_DIGITS).toContain(identifier.charAt(VARIANT_INDEX));
    }
  });

  it("stamps the clock it read and keeps identifiers in timestamp order", () => {
    // Arrange: two readings one millisecond apart.
    const earlier = uuid7(EARLIER_CLOCK);
    const later = uuid7(LATER_CLOCK);

    // Assert: the timestamp field is the clock, big-endian, so the prefix orders the identifiers.
    expect(timestampOf(earlier)).toBe(EARLIER_CLOCK);
    expect(timestampOf(later)).toBe(LATER_CLOCK);
    expect(timestampOf(earlier)).toBeLessThan(timestampOf(later));
    expect(earlier < later).toBe(true);
  });

  it("reads the platform clock when no reading is given", () => {
    // Act: mint against the real clock, bounded by readings taken either side of the call.
    const before = Date.now();
    const identifier = uuid7();
    const after = Date.now();

    // Assert: the stamp is a real reading rather than a constant or a guess.
    expect(timestampOf(identifier)).toBeGreaterThanOrEqual(before);
    expect(timestampOf(identifier)).toBeLessThanOrEqual(after);
  });

  it("differs in its random bits when many mints share one millisecond", () => {
    // Act: mint repeatedly from a single clock reading, which only the random bits can separate.
    const identifiers = Array.from({ length: SAME_MILLISECOND_MINTS }, () => uuid7(EARLIER_CLOCK));

    // Assert: no duplicate, and every mint still names the same millisecond.
    expect(new Set(identifiers).size).toBe(SAME_MILLISECOND_MINTS);
    for (const identifier of identifiers) {
      expect(timestampOf(identifier)).toBe(EARLIER_CLOCK);
    }
  });

  it("takes its random bits from the platform's cryptography and touches nothing else", () => {
    // Arrange: watch the platform's cryptographic source and every source it must not use.
    const randomValues = vi.spyOn(crypto, "getRandomValues");
    const mathRandom = vi.spyOn(Math, "random");
    const storageRead = vi.spyOn(Storage.prototype, "getItem");
    const storageWrite = vi.spyOn(Storage.prototype, "setItem");
    const storageRemove = vi.spyOn(Storage.prototype, "removeItem");
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);

    // Act: mint several identifiers, so a per-call fallback would be observable.
    const identifiers = Array.from({ length: 16 }, () => uuid7(EARLIER_CLOCK));

    // Assert: the random bits came from the platform, and no fallback, storage or request ran.
    expect(randomValues).toHaveBeenCalledTimes(16);
    for (const call of randomValues.mock.calls) {
      expect(call[0]).toBeInstanceOf(Uint8Array);
      expect((call[0] as Uint8Array).length).toBe(16);
    }
    expect(mathRandom).not.toHaveBeenCalled();
    expect(storageRead).not.toHaveBeenCalled();
    expect(storageWrite).not.toHaveBeenCalled();
    expect(storageRemove).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(new Set(identifiers).size).toBe(16);
  });
});
