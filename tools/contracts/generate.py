"""Regenerate the public schema and client, or check the checked-in copies."""

import argparse
import json
import subprocess
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from sqlalchemy import create_engine

from app.assist.bot.contracts import CONTRACT_VERSION as BOT_VERSION
from app.assist.bot.routes import bot_router
from app.assist.briefing.contracts import CONTRACT_VERSION as BRIEFINGS_VERSION
from app.assist.briefing.routes import briefing_router
from app.assist.camera.contracts import CONTRACT_VERSION as CAMERA_VERSION
from app.assist.camera.routes import camera_router
from app.assist.photos.contracts import CONTRACT_VERSION as PHOTOS_VERSION
from app.assist.photos.routes import photo_router
from app.assist.questions.contracts import CONTRACT_VERSION as QUESTIONS_VERSION
from app.assist.questions.routes import question_router
from app.audit.contracts import CONTRACT_VERSION as AUDIT_VERSION
from app.audit.routes import audit_router
from app.centre.handover.contracts import CONTRACT_VERSION as HANDOVER_VERSION
from app.centre.handover.routes import handover_router
from app.centre.outages.contracts import CONTRACT_VERSION as OUTAGES_VERSION
from app.centre.outages.routes import outage_router
from app.centre.readings.contracts import CONTRACT_VERSION as READINGS_VERSION
from app.centre.readings.routes import reading_router
from app.centre.writer.contracts import CONTRACT_VERSION as LOOPS_VERSION
from app.centre.writer.routes import loop_router
from app.finance.comparison.contracts import CONTRACT_VERSION as BILLING_VERSION
from app.finance.comparison.routes import comparison_router
from app.finance.expenses.contracts import CONTRACT_VERSION as EXPENSES_VERSION
from app.finance.expenses.routes import expense_router
from app.finance.rates.contracts import CONTRACT_VERSION as RATES_VERSION
from app.finance.rates.routes import rate_router
from app.finance.receipts.contracts import CONTRACT_VERSION as RECEIPTS_VERSION
from app.finance.receipts.routes import receipt_router
from app.finance.rehearsal.contracts import CONTRACT_VERSION as EXERCISES_VERSION
from app.finance.rehearsal.routes import exercise_router
from app.finance.scheme.contracts import CONTRACT_VERSION as SCHEME_VERSION
from app.finance.scheme.routes import scheme_router
from app.followup.contracts import CONTRACT_VERSION as FOLLOWUP_VERSION
from app.followup.routes import followup_router
from app.hardware.contracts import CONTRACT_VERSION as HARDWARE_VERSION
from app.hardware.routes import hardware_router
from app.identity.access import Access, Binding, FixedRoles
from app.main import app
from app.monthly.contracts import CONTRACT_VERSION as MONTHLY_VERSION
from app.monthly.routes import monthly_router
from app.names.contracts import CONTRACT_VERSION as NAMES_VERSION
from app.names.routes import name_router
from app.network.contracts import CONTRACT_VERSION as NETWORK_VERSION
from app.network.routes import network_router
from app.people.contracts import CONTRACT_VERSION as PEOPLE_VERSION
from app.people.routes import people_router
from app.places.contracts import CONTRACT_VERSION as PLACES_VERSION
from app.places.routes import place_router
from app.reporting.digest.contracts import CONTRACT_VERSION as DIGEST_VERSION
from app.reporting.digest.routes import digest_router
from app.reporting.metrics.contracts import CONTRACT_VERSION as METRICS_VERSION
from app.reporting.metrics.routes import metric_router
from app.reporting.summary.contracts import CONTRACT_VERSION as SUMMARY_VERSION
from app.reporting.summary.routes import summary_router
from app.roster.walkins.contracts import CONTRACT_VERSION as WALK_INS_VERSION
from app.roster.walkins.routes import walk_ins_router
from app.sessions.contracts import CONTRACT_VERSION as SESSIONS_VERSION
from app.sessions.downtime.contracts import CONTRACT_VERSION as DOWNTIME_VERSION
from app.sessions.downtime.routes import downtime_router
from app.sessions.routes import session_router
from app.stock.availability.contracts import CONTRACT_VERSION as AVAILABILITY_VERSION
from app.stock.availability.routes import availability_router
from app.stock.conflicts.contracts import CONTRACT_VERSION as CONFLICTS_VERSION
from app.stock.conflicts.routes import conflict_router
from app.stock.counts.contracts import CONTRACT_VERSION as COUNTS_VERSION
from app.stock.counts.routes import count_router
from app.stock.decisions.contracts import CONTRACT_VERSION as DECISIONS_VERSION
from app.stock.decisions.routes import decision_router
from app.stock.issue.contracts import CONTRACT_VERSION as STOCK_VERSION
from app.stock.issue.routes import issue_router
from app.stock.opening.contracts import CONTRACT_VERSION as OPENING_VERSION
from app.stock.opening.routes import opening_router
from app.stock.planning.contracts import CONTRACT_VERSION as PLANNING_VERSION
from app.stock.planning.routes import planning_router
from app.stock.receiving.contracts import CONTRACT_VERSION as RECEIVING_VERSION
from app.stock.receiving.routes import receiving_router
from app.stock.reuse.contracts import CONTRACT_VERSION as REUSE_VERSION
from app.stock.reuse.routes import reuse_router
from app.stock.shipments.contracts import CONTRACT_VERSION as SHIPMENTS_VERSION
from app.stock.shipments.routes import shipments_router
from app.stock.warehouse.contracts import CONTRACT_VERSION as WAREHOUSE_VERSION
from app.stock.warehouse.routes import warehouse_router
from app.sync.contracts import CONTRACT_VERSION as SYNC_VERSION
from app.sync.routes import sync_router
from app.usage.contracts import CONTRACT_VERSION as USAGE_VERSION
from app.usage.policy import UsagePolicy
from app.usage.routes import usage_router

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "contracts"
CLIENT = ROOT / "web/src/generated/client.ts"
ANNOTATIONS = ("x-contract-versions", "x-planned-operations")


def load_schema(name: str) -> dict[str, Any]:
    return dict(json.loads((CONTRACTS / f"{name}.json").read_text()))


def session_document() -> dict[str, Any]:
    """Describe the routes that exist only when the identity service is configured."""

    def unavailable(request: Request) -> tuple[str, Binding]:
        raise PermissionError

    described = FastAPI()
    access = Access(create_engine("sqlite://"), "", (), FixedRoles())
    described.include_router(session_router(access, unavailable, unavailable))
    described.include_router(loop_router(access, unavailable))
    described.include_router(reading_router(access, unavailable, unavailable))
    described.include_router(outage_router(access, unavailable, unavailable))
    described.include_router(availability_router(access, unavailable, unavailable))
    described.include_router(receiving_router(access, unavailable, unavailable))
    described.include_router(opening_router(access, unavailable, unavailable))
    described.include_router(warehouse_router(access, unavailable, unavailable))
    described.include_router(shipments_router(access, unavailable, unavailable))
    described.include_router(planning_router(access, unavailable))
    described.include_router(walk_ins_router(access, unavailable, unavailable))
    described.include_router(downtime_router(access, unavailable, unavailable))
    described.include_router(hardware_router(access, unavailable, unavailable))
    described.include_router(reuse_router(access, unavailable, unavailable))
    described.include_router(audit_router(access, unavailable))
    described.include_router(people_router(access, unavailable, unavailable))
    described.include_router(place_router(access, unavailable, unavailable))
    described.include_router(
        usage_router(access, unavailable, unavailable, UsagePolicy())
    )
    described.include_router(conflict_router(access, unavailable, unavailable))
    described.include_router(handover_router(access, unavailable, unavailable))
    described.include_router(sync_router(access, unavailable, unavailable))
    described.include_router(decision_router(access, unavailable, unavailable))
    described.include_router(expense_router(access, unavailable, unavailable))
    described.include_router(rate_router(access, unavailable, unavailable))
    described.include_router(receipt_router(access, unavailable, unavailable))
    described.include_router(exercise_router(access, unavailable))
    described.include_router(photo_router(access, unavailable, unavailable))
    described.include_router(bot_router(access, unavailable, unavailable))
    described.include_router(briefing_router(access, unavailable, unavailable))
    described.include_router(question_router(access, unavailable))
    described.include_router(name_router(access, unavailable))
    described.include_router(network_router(access, unavailable))
    described.include_router(monthly_router(access, unavailable, unavailable))
    described.include_router(camera_router(access, unavailable, unavailable))
    described.include_router(scheme_router(access, unavailable, unavailable))
    described.include_router(followup_router(access, unavailable, unavailable))
    described.include_router(digest_router(access, unavailable, unavailable))
    described.include_router(issue_router(access, unavailable, unavailable))
    described.include_router(count_router(access, unavailable, unavailable))
    described.include_router(metric_router(access, unavailable, unavailable))
    described.include_router(summary_router(access, unavailable))
    described.include_router(comparison_router(access, unavailable, unavailable))
    return described.openapi()


def document() -> dict[str, Any]:
    doc = app.openapi().copy()
    sessions = session_document()
    doc["paths"] = {**doc["paths"], **sessions["paths"]}
    doc["x-planned-operations"] = []
    doc["x-contract-versions"] = {
        "sessions": SESSIONS_VERSION,
        "loops": LOOPS_VERSION,
        "readings": READINGS_VERSION,
        "outages": OUTAGES_VERSION,
        "availability": AVAILABILITY_VERSION,
        "audit": AUDIT_VERSION,
        "people": PEOPLE_VERSION,
        "places": PLACES_VERSION,
        "usage": USAGE_VERSION,
        "opening": OPENING_VERSION,
        "warehouse": WAREHOUSE_VERSION,
        "shipments": SHIPMENTS_VERSION,
        "planning": PLANNING_VERSION,
        "walk-ins": WALK_INS_VERSION,
        "downtime": DOWNTIME_VERSION,
        "hardware": HARDWARE_VERSION,
        "receiving": RECEIVING_VERSION,
        "reuse": REUSE_VERSION,
        "conflicts": CONFLICTS_VERSION,
        "handover": HANDOVER_VERSION,
        "sync": SYNC_VERSION,
        "decisions": DECISIONS_VERSION,
        "expenses": EXPENSES_VERSION,
        "rates": RATES_VERSION,
        "receipts": RECEIPTS_VERSION,
        "exercises": EXERCISES_VERSION,
        "scheme": SCHEME_VERSION,
        "photos": PHOTOS_VERSION,
        "bot": BOT_VERSION,
        "briefings": BRIEFINGS_VERSION,
        "questions": QUESTIONS_VERSION,
        "names": NAMES_VERSION,
        "network": NETWORK_VERSION,
        "monthly": MONTHLY_VERSION,
        "camera_trial": CAMERA_VERSION,
        "followup": FOLLOWUP_VERSION,
        "digests": DIGEST_VERSION,
        "stock": STOCK_VERSION,
        "counts": COUNTS_VERSION,
        "billing": BILLING_VERSION,
        "metrics": METRICS_VERSION,
        "summaries": SUMMARY_VERSION,
    }
    schemas = {**doc["components"]["schemas"], **sessions["components"]["schemas"]}
    schemas["EventEnvelope"] = load_schema("events")
    schemas["TenantScope"] = schemas["EventEnvelope"]["properties"]["scope"]
    schemas["ApiError"] = load_schema("errors")
    errors = {
        401: "Unauthenticated",
        403: "Forbidden",
        404: "Resource unavailable",
        409: "Conflict",
        422: "Invalid input",
        503: "Policy unavailable",
    }
    doc["components"] = {
        "schemas": schemas,
        "responses": {
            f"Error{status}": {
                "description": message,
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/ApiError"}
                    }
                },
            }
            for status, message in errors.items()
        },
    }
    return doc


def ts_type(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    for choice in ("anyOf", "oneOf"):
        if choice in schema:
            return " | ".join(ts_type(option) for option in schema[choice])
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        return " | ".join(json.dumps(value) for value in schema["enum"])
    kind = schema["type"]
    if kind == "array":
        items = ts_type(schema["items"])
        return f"Array<{items}>"
    if kind == "object":
        if "properties" not in schema:
            values = schema.get("additionalProperties")
            if isinstance(values, dict):
                return f"Record<string, {ts_type(values)}>"
            return "Record<string, unknown>"
        fields = []
        for name, prop in schema["properties"].items():
            optional = "" if name in schema.get("required", []) else "?"
            fields.append(f"{json.dumps(name)}{optional}: {ts_type(prop)};")
        return "{ " + " ".join(fields) + " }"
    return {
        "string": "string",
        "integer": "number",
        "number": "number",
        "boolean": "boolean",
        "null": "null",
    }[kind]


def json_schema(content: dict[str, Any]) -> dict[str, Any]:
    return dict(content["content"]["application/json"]["schema"])


def ts_operation(path: str, method: str, operation: dict[str, Any]) -> list[str]:
    """Write one typed call. Header names keep their contract meaning."""
    headers = {
        "Idempotency-Key": "key",
        "If-Match": "version",
        "X-Roster-SHA256": "checksum",
        "X-Bot-Sender": "sender",
    }
    fields, query, sent = [], [], []
    target = path
    for parameter in operation.get("parameters", []):
        name, place = parameter["name"], parameter["in"]
        optional = "" if parameter["required"] else "?"
        if place == "header":
            field = headers[name]
            kind = "number" if field == "version" else "string"
            sent.append(f"{json.dumps(name)}: String(input.{field})")
        else:
            field = name
            kind = ts_type(parameter["schema"])
            if place == "path":
                target = target.replace(
                    "{" + name + "}", "${encodeURIComponent(input." + name + ")}"
                )
            else:
                query.append(name)
        fields.append(f"{field}{optional}: {kind};")
    success = operation["responses"][
        "201" if "201" in operation["responses"] else "200"
    ]
    binary = "application/json" not in success["content"]
    result = "Blob" if binary else ts_type(json_schema(success))
    url = f"`{target}`"
    if query:
        pairs = ", ".join(f"{name}: input.{name}" for name in query)
        url += f" + queryString({{ {pairs} }})"
    if method == "get":
        call = (
            f"apiBlob({url}, input.signal)"
            if binary
            else f"apiGet<{result}>({url}, input.signal)"
        )
    else:
        fields.append("csrf: string;")
        content = operation["requestBody"]["content"]
        if "application/octet-stream" in content:
            fields.append("body: Blob;")
            body, media = "input.body", "application/octet-stream"
        elif "text/csv" in content:
            fields.append("body: string;")
            body, media = "input.body", "text/csv"
        else:
            fields.append(f"body: {ts_type(json_schema(operation['requestBody']))};")
            body, media = "JSON.stringify(input.body)", "application/json"
        call = (
            f"apiPost<{result}>({url}, input.csrf, {body}, {json.dumps(media)}, "
            f"input.signal, {{ {', '.join(sent)} }})"
        )
    fields.append("signal?: AbortSignal;")
    return [
        f"export function {operation['operationId']}(input: {{ {' '.join(fields)} }}): Promise<{result}> {{",
        f"  return {call};",
        "}",
    ]


def outputs() -> dict[Path, str]:
    doc = document()
    lines = ["// Generated by python -m tools.contracts.generate."]
    for name, schema in sorted(doc["components"]["schemas"].items()):
        lines.append(f"export type {name} = {ts_type(schema)};")
    for path, item in sorted(doc["paths"].items()):
        if path.startswith("/api/"):
            for method, operation in sorted(item.items()):
                lines.extend(ts_operation(path, method, operation))
            continue
        operation = item["get"]
        ref = operation["responses"]["200"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        name = operation["operationId"].split("_")[0]
        lines.extend(
            [
                f"export async function {name}(base: URL, request = fetch): Promise<{ref.split('/')[-1]}> {{",
                f"  const response = await request(new URL({json.dumps(path)}, base));",
                "  if (!response.ok) throw new Error(`HTTP ${response.status}`);",
                "  return response.json();",
                "}",
            ]
        )
    lines.extend(
        [
            "export type Context = { operator_id: string; site_id: string; entity_id: string | null };",
            "export class ApiFailure extends Error { constructor(public status: number, public detail: ApiError | null = null) { super(`HTTP ${status}`); } }",
            "async function failure(response: Response): Promise<ApiFailure> {",
            "  const detail: unknown = await response.json().catch(() => null);",
            '  const known = typeof detail === "object" && detail !== null && "code" in detail;',
            '  if (known && detail.code === "session_changed" && view) left();',
            "  return new ApiFailure(response.status, known ? (detail as ApiError) : null);",
            "}",
            "// Which session the page shows. Another tab can change it for the whole browser.",
            'let view = "";',
            "let left = (): void => {};",
            "export function showing(session: string, changed = (): void => {}): void { view = session; left = changed; }",
            'const asked = (): Record<string, string> => (view ? { "x-session-view": view } : {});',
            "function queryString(values: Record<string, string | number | boolean | null | undefined>): string {",
            "  const query = new URLSearchParams();",
            "  for (const [name, value] of Object.entries(values)) if (value !== undefined && value !== null) query.set(name, String(value));",
            "  return `?${query}`;",
            "}",
            "// While somebody works without a connection, no call may use an older session.",
            "let cut = false;",
            "export function cutOff(value: boolean): void { cut = value; }",
            'function connected(): void { if (cut) throw new TypeError("Working without a connection"); }',
            "export async function apiGet<T>(path: string, signal?: AbortSignal, headers: Record<string, string> = {}): Promise<T> {",
            "  connected();",
            '  const response = await fetch(path, { credentials: "same-origin", headers: { ...headers, ...asked() }, signal, cache: "no-store" });',
            "  if (!response.ok) throw await failure(response); return response.json() as Promise<T>;",
            "}",
            "async function apiBlob(path: string, signal?: AbortSignal): Promise<Blob> {",
            "  connected();",
            '  const response = await fetch(path, { credentials: "same-origin", headers: asked(), signal, cache: "no-store" });',
            "  if (!response.ok) throw await failure(response); return response.blob();",
            "}",
            'export async function apiPost<T>(path: string, csrf: string, body?: BodyInit, contentType = "application/json", signal?: AbortSignal, headers: Record<string, string> = {}): Promise<T> {',
            "  connected();",
            '  const response = await fetch(path, { method: "POST", credentials: "same-origin", headers: { ...headers, "x-csrf-token": csrf, "content-type": contentType }, body, signal, cache: "no-store" });',
            "  if (!response.ok) throw await failure(response); return response.status === 204 ? undefined as T : response.json() as Promise<T>;",
            "}",
        ]
    )
    prettier = ROOT / "web/node_modules/prettier/bin/prettier.cjs"
    formatted = subprocess.run(
        ["node", str(prettier), "--parser", "typescript"],
        input="\n".join(lines),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {
        CONTRACTS / "openapi.json": json.dumps(doc, indent=2, sort_keys=True) + "\n",
        CLIENT: formatted,
    }


def compatible(previous: Any, current: Any, path: tuple[str, ...] = ()) -> None:
    """Reject changed or removed contract elements and newly mandatory fields."""
    if isinstance(previous, dict) and isinstance(current, dict):
        if not path:
            # Notes about the contract, not part of what a client relies on.
            previous = {k: v for k, v in previous.items() if k not in ANNOTATIONS}
        if isinstance(previous.get("type"), str):
            additions = current.keys() - previous.keys()
            if additions - {"properties", "description", "title", "examples"}:
                raise ValueError("New schema constraint at " + "/".join(path))
        for key, value in previous.items():
            if key not in current:
                raise ValueError("Removed " + "/".join((*path, key)))
            compatible(value, current[key], (*path, key))
        if path and path[-1] != "properties" and previous.get("type") == "object":
            if set(current.get("required", [])) - set(previous.get("required", [])):
                raise ValueError("New required field at " + "/".join(path))
        return
    if previous != current:
        raise ValueError("Changed " + "/".join(path))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--git-base")
    args = parser.parse_args()
    if args.baseline:
        compatible(json.loads(args.baseline.read_text()), document())
    if args.git_base:
        base = args.git_base
        paths = subprocess.check_output(
            [
                "git",
                "ls-tree",
                "-r",
                "--name-only",
                base,
                "--",
                "contracts/openapi.json",
            ],
            text=True,
        )
        if paths.strip():
            previous = subprocess.check_output(
                ["git", "show", f"{base}:contracts/openapi.json"]
            )
            compatible(json.loads(previous), document())
        changed = subprocess.check_output(
            [
                "git",
                "diff",
                "--no-renames",
                "--diff-filter=MDT",
                "--name-only",
                base,
                "--",
                "db/migrations/versions",
            ],
            text=True,
        )
        if changed.strip():
            raise SystemExit("Published migration changed: " + changed.strip())
    for path, content in outputs().items():
        if args.check:
            if path.read_text() != content:
                raise SystemExit(f"Generated contract drift: {path.name}")
        else:
            path.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
