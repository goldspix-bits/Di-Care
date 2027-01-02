/**
 * A key no other screen or tablet has. Browsers offer `randomUUID` only on a secure
 * address, and `getRandomValues` everywhere.
 */
export function newKey(source = globalThis.crypto) {
    if (typeof source.randomUUID === "function")
        return source.randomUUID();
    const bytes = source.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (one) => one.toString(16).padStart(2, "0"));
    return [4, 2, 2, 2, 6]
        .map((length) => hex.splice(0, length).join(""))
        .join("-");
}
