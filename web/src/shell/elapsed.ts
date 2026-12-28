/**
 * How long ago this was called, in milliseconds. The clock of a tablet can be set back,
 * and the other one can stand still while it sleeps. The longer of the two counts.
 */
export function elapsed(now: () => number = () => Date.now()): () => number {
  const [clock, steady] = [now(), performance.now()];
  return () => Math.max(now() - clock, performance.now() - steady);
}
