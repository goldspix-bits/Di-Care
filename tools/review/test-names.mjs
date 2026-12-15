import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const compiler = process.env.DI_CARE_TYPESCRIPT;
if (!compiler || !path.isAbsolute(compiler)) throw Error("Trusted TypeScript installation required");
const ts = createRequire(import.meta.url)(compiler);
if (ts.version !== "5.8.3") throw Error("Unexpected TypeScript compiler version");

function names(source) {
  const file = ts.createSourceFile("suite.test.ts", source, ts.ScriptTarget.Latest, true);
  if (file.parseDiagnostics.length) throw Error("Invalid TypeScript test file");
  const imports = new Set();
  const accepted = new Set();
  const result = [];
  for (const statement of file.statements) {
    if (ts.isImportDeclaration(statement) && statement.moduleSpecifier.text === "node:test") {
      const clause = statement.importClause;
      if (clause?.name) {
        imports.add(clause.name.text);
        accepted.add(clause.name);
      }
      if (clause?.namedBindings) {
        if (!ts.isNamedImports(clause.namedBindings)) throw Error("Unsupported test registration");
        for (const element of clause.namedBindings.elements) {
          const name = (element.propertyName || element.name).text;
          if (!["test", "it"].includes(name)) throw Error("Unsupported test registration");
          imports.add(element.name.text);
          accepted.add(element.name);
          accepted.add(element.propertyName);
        }
      }
    }
  }
  for (const statement of file.statements) {
    if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression)) continue;
    const call = statement.expression;
    if (!ts.isIdentifier(call.expression) || !imports.has(call.expression.text)) continue;
    const name = call.arguments[0];
    if (!name || !ts.isStringLiteralLike(name)) throw Error("Static test name required");
    accepted.add(call.expression);
    result.push(name.text);
  }
  function visit(node) {
    if (ts.isIdentifier(node) && imports.has(node.text) && !accepted.has(node)) {
      throw Error("Unsupported test registration");
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
  if (!result.length) throw Error("No static node:test cases");
  return result;
}

process.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(0, "utf8")).map(names)));
