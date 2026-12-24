const LINK =
  /^#report=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/;

/** The report that an address names. The address gives no access to it. */
export function linkedReport(hash: string): string | null {
  return LINK.exec(hash)?.[1] ?? null;
}
export function reportHash(digest_id: string | null): string {
  return digest_id ? `#report=${digest_id}` : "";
}
