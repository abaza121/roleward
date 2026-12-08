/*
 * RFC 9562 version 7 identifier minting, for the one record identifier the review page mints
 * itself.
 *
 * The contract's `ProfileId` is `profile:<uuid7>` (D-04's instance grammar), and no route publishes
 * a profile identifier before the first review exists, so the page that creates that first profile
 * has to name the record it is about to create. `crypto.randomUUID()` produces a version 4
 * identifier, which the grammar refuses, so this module produces the time-ordered layout instead:
 * the high 48 bits are the millisecond clock and the rest is the platform's cryptographic
 * randomness.
 *
 * The module is one exported function with no state: it reads the clock and
 * `crypto.getRandomValues`, it performs no request, and it touches no storage, cookie or module
 * variable. A caller can therefore mint an identifier while rendering without a side effect
 * escaping the call.
 */

/** Octets of a UUID, and so the number of random octets one mint asks the platform for. */
const OCTET_COUNT = 16;

/** Octets the 48-bit millisecond timestamp occupies at the front of the identifier. */
const TIMESTAMP_OCTETS = 6;

/** Values one octet can hold, which is also the divisor the big-endian timestamp reads by. */
const OCTET_RADIX = 256;

/** Divisor that keeps a clock reading inside the 48 bits the timestamp field carries. */
const TIMESTAMP_MODULUS = OCTET_RADIX ** TIMESTAMP_OCTETS;

/** Octet whose high nibble carries the version; the seventh byte of the identifier. */
const VERSION_OCTET = 6;

/** Version nibble `7` (`0b0111`) in the high four bits of the seventh octet. */
const VERSION_BITS = 0x70;

/** Octet whose two high bits carry the variant; the ninth byte of the identifier. */
const VARIANT_OCTET = 8;

/** Variant bits `0b10` in the two high bits of the ninth octet, as RFC 9562 requires. */
const VARIANT_BITS = 0x80;

/** Low four bits of an octet, kept for `rand_a` behind the version nibble. */
const LOW_NIBBLE = 0x0f;

/** Low six bits of an octet, kept for `rand_b` behind the variant bits. */
const LOW_SIX_BITS = 0x3f;

/** Hex characters one formatted identifier has, without its four hyphens. */
const HEX_DIGITS = 32;

/**
 * Reduces a millisecond clock reading to the 48 bits the timestamp field can carry.
 *
 * A `Date.now()` reading is non-negative and far below 2^48, so the reduction is the identity in
 * practice; it exists so a caller-supplied clock cannot write past the field into the version
 * nibble.
 * @param milliseconds Millisecond clock reading, which must be non-negative.
 * @returns The reading modulo 2^48.
 */
function keptTimestamp(milliseconds: number): number {
  return Math.trunc(milliseconds) % TIMESTAMP_MODULUS;
}

/**
 * Reads one octet of the big-endian timestamp the identifier's first six octets hold.
 *
 * Writing the clock most-significant octet first is what makes identifiers minted in different
 * milliseconds sort in the order they were minted, because the timestamp is the prefix the
 * comparison reads first.
 * @param timestamp Clock reading already reduced to 48 bits.
 * @param position Offset of the octet in the timestamp field, front-most first.
 * @returns The octet value at that position.
 */
function timestampOctet(timestamp: number, position: number): number {
  const divisor = OCTET_RADIX ** (TIMESTAMP_OCTETS - 1 - position);
  return Math.floor(timestamp / divisor) % OCTET_RADIX;
}

/**
 * Formats sixteen octets as the hyphenated 36-character UUID a contract identifier carries.
 * @param octets Octets of the identifier, already carrying the timestamp, version and variant bits.
 * @returns The lowercase UUID string, without a type prefix.
 */
function formatUuid(octets: readonly number[]): string {
  const hex = octets.map((octet) => octet.toString(16).padStart(2, "0")).join("");
  if (hex.length !== HEX_DIGITS) {
    throw new RangeError(`the identifier layout produced ${hex.length} hex digits`);
  }
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20, 32),
  ].join("-");
}

/**
 * Mints one RFC 9562 version 7 identifier.
 *
 * The 128 bits are laid out as RFC 9562 §5.7 defines the time-ordered layout: bits 0-47 are the
 * millisecond clock, big-endian; bits 48-51 are the version nibble `7`; bits 52-63 are 12 random
 * `rand_a` bits; bits 64-65 are the variant bits `0b10`; and bits 66-127 are 62 random `rand_b`
 * bits. The random bits come from `crypto.getRandomValues`, so two mints in the same millisecond
 * still differ, while two mints in different milliseconds keep their order in the timestamp
 * prefix.
 * @param milliseconds The clock reading to stamp, or the current time when omitted.
 * @returns A 36-character lowercase UUIDv7 string, such as
 * `0190f3a0-1000-7000-8000-abcdefabcdef`.
 */
export function uuid7(milliseconds: number = Date.now()): string {
  const timestamp = keptTimestamp(milliseconds);
  // The platform's cryptographic randomness fills every octet first; the fields the layout fixes
  // then overwrite the octets that carry the timestamp, the version and the variant.
  const octets = Array.from(
    crypto.getRandomValues(new Uint8Array(OCTET_COUNT)),
    (randomOctet, index) => {
      if (index < TIMESTAMP_OCTETS) {
        return timestampOctet(timestamp, index);
      }
      if (index === VERSION_OCTET) {
        return VERSION_BITS | (randomOctet & LOW_NIBBLE);
      }
      if (index === VARIANT_OCTET) {
        return VARIANT_BITS | (randomOctet & LOW_SIX_BITS);
      }
      return randomOctet;
    },
  );
  return formatUuid(octets);
}
