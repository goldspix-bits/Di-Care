export type Health = { status: "ok" };

export async function readHealth(
  request: typeof fetch = fetch,
): Promise<Health> {
  const response = await request("/health");
  if (!response.ok) {
    throw new Error(`Health request failed with HTTP ${response.status}`);
  }
  const payload: unknown = await response.json();
  if (
    typeof payload !== "object" ||
    payload === null ||
    !("status" in payload) ||
    payload.status !== "ok"
  ) {
    throw new Error("Invalid health response");
  }
  return { status: "ok" };
}
