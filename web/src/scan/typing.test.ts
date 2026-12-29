import assert from "node:assert/strict";
import test from "node:test";
import { watchTyping } from "./typing.ts";

const enter = (code: string, gap: number, late: number[] = []) => {
  let at = 0;
  const typing = watchTyping(() => at);
  for (let n = 1; n <= code.length; n++) {
    at += late.includes(n) ? 400 : gap;
    typing.changed(code.slice(0, n), "insertText");
  }
  return typing;
};

test("keys within a few milliseconds come from a scanner", () => {
  assert.equal(enter("DZ-00017", 8).byHand(), false);
  assert.equal(enter("DZ-00017", 45).byHand(), false);
});

test("keys at the speed of a hand are typed", () => {
  assert.equal(enter("DZ-00017", 180).byHand(), true);
  assert.equal(enter("DZ-00017", 8, [3, 4, 5, 6]).byHand(), true);
  // One slow key can be a busy tablet too, but nothing tells it from a hand.
  for (const late of [[4], [7, 8], [8]])
    assert.equal(enter("DZ-00017", 8, late).byHand(), true, String(late));
});

test("a whole code at once is a scan, and a pasted one is not", () => {
  const typing = watchTyping(() => 0);
  typing.changed("DZ-00017", "insertText");
  assert.equal(typing.byHand(), false);
  typing.changed("DZ-00018", "insertFromPaste");
  assert.equal(typing.byHand(), true);
});

test("a correction is typed, and the next code starts again", () => {
  const typing = enter("DZ-00017", 8);
  typing.changed("DZ-0001", "deleteContentBackward");
  assert.equal(typing.byHand(), true);
  typing.changed("", "deleteContentBackward");
  assert.equal(typing.byHand(), false);
});

test("a code that somebody brings back or drops in was not scanned", () => {
  for (const how of ["historyUndo", "historyRedo", "insertFromDrop"]) {
    const typing = watchTyping(() => 0);
    typing.changed("D", "deleteContentBackward");
    typing.changed("DZ-7", how);
    assert.equal(typing.byHand(), true, how);
  }
});

test("a code that was there already is corrected by hand, however short it is", () => {
  const typing = watchTyping(() => 0);
  typing.changed("DZ");
  typing.changed("D", "deleteContentBackward");
  typing.changed("DZ", "insertText");
  assert.equal(typing.byHand(), true);
  // A scanner types over everything that was selected.
  typing.changed("D", "insertText");
  typing.changed("DZ", "insertText");
  assert.equal(typing.byHand(), false);
});

test("a short code that is typed slowly was not scanned", () => {
  assert.equal(enter("DZ", 180).byHand(), true);
  assert.equal(enter("DZ", 8).byHand(), false);
});

test("a scanned code in which a character is replaced was entered by hand", () => {
  const typing = enter("DZ-00017", 8);
  typing.changed("DZ-00018", "insertText");
  assert.equal(typing.byHand(), true);
});

test("a character that is added later was entered by hand", () => {
  let at = 0;
  const typing = watchTyping(() => at);
  typing.changed("DZ-0001", "insertText");
  at = 60;
  typing.changed("DZ-00017", "insertText");
  assert.equal(typing.byHand(), true);
});

test("one character cannot tell a scanner from a hand", () => {
  const typing = watchTyping(() => 0);
  typing.changed("DZ-00017", "insertText");
  typing.changed("8", "insertText");
  assert.equal(typing.byHand(), true);
});

test("only plain text at once can come from a scanner", () => {
  for (const how of ["insertCompositionText", "insertReplacementText"]) {
    const typing = watchTyping(() => 0);
    typing.changed("DZ-00017", how);
    assert.equal(typing.byHand(), true, how);
  }
});

test("keys that waited for a busy tablet keep the time at which they were pressed", () => {
  const queued = (gap: number): boolean => {
    let at = 5000;
    const typing = watchTyping(() => ++at);
    [..."DZ-00017"].forEach((_, n) => {
      typing.pressed(1000 + n * gap);
      typing.changed("DZ-00017".slice(0, n + 1), "insertText");
    });
    return typing.byHand();
  };
  assert.equal(queued(180), true);
  assert.equal(queued(8), false);
});
