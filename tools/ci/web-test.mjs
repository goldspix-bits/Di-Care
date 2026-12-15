import { resolve } from "node:path";
import { run } from "node:test";

const files = process.argv.slice(2);
if (files.length === 0) {
  console.error("No web test files selected");
  process.exit(1);
}

let summary;
const emptyFiles = [];
for await (const { type, data } of run({ files })) {
  if (type === "test:pass") {
    // Node reports an empty test file as a synthetic pass at line 1.
    if (
      data.line === 1 &&
      data.column === 1 &&
      resolve(data.name) === resolve(data.file)
    ) {
      emptyFiles.push(data.name);
    } else if (data.details.type === "test") {
      console.log(`PASS ${data.name}`);
    }
  } else if (type === "test:fail") {
    console.error(`FAIL ${data.name}`, data.details.error);
  } else if (type === "test:summary" && !data.file) {
    summary = data;
  }
}

if (summary) {
  console.log(JSON.stringify(summary.counts));
}
if (emptyFiles.length > 0) {
  console.error(`No web tests collected in ${emptyFiles.join(", ")}`);
}
if (
  emptyFiles.length > 0 ||
  !summary?.success ||
  summary.counts.tests === 0 ||
  summary.counts.passed !== summary.counts.tests
) {
  process.exitCode = 1;
}
