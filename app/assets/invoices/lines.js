import { minor } from "../rates/money.js";
import { hasHundredths } from "../shell/amount.js";
export const COLUMNS = "source,line_ref,revision,source_booking_id,service_date,code,amount,currency,ownership";
/** Read a file of invoice lines. One wrong line stops the whole file. */
export function readLines(csv) {
    const rows = csv
        .replace(/^\uFEFF/, "")
        .split(/\r?\n/)
        .filter((row) => row.trim());
    if (rows.shift()?.trim() !== COLUMNS)
        return `The first line has to be: ${COLUMNS}`;
    if (!rows.length)
        return "This file has no invoice line.";
    if (rows.length > 500)
        return "Send at most 500 lines in one file.";
    const lines = [];
    for (const [n, row] of rows.entries()) {
        const wrong = (what) => `Line ${n + 2}: ${what}`;
        if (row.includes('"'))
            return wrong("quotation marks are not supported.");
        const cells = row.split(",").map((cell) => cell.trim());
        if (cells.length !== 9)
            return wrong("9 columns are needed.");
        const [source, line_ref, revision, booking, day, code, amount] = cells;
        if (!source || !line_ref || !booking || !code)
            return wrong("the source, line, booking and code are needed.");
        if (!/^[1-9]\d{0,8}$/.test(revision))
            return wrong("the revision is a number from 1.");
        if (!/^\d{4}-\d{2}-\d{2}$/.test(day))
            return wrong("write the date like 2026-12-31.");
        const amount_minor = amount ? minor(amount) : null;
        if (amount && amount_minor === null)
            return wrong("write the amount like 3000 or 3000.50.");
        const currency = cells[7].toUpperCase();
        if (amount && currency && !hasHundredths(currency))
            return wrong(`an amount in ${currency} cannot be read here.`);
        const ownership = cells[8].toUpperCase();
        if (ownership && !["FIRST", "REPEAT", "BYO"].includes(ownership))
            return wrong("the ownership is FIRST, REPEAT, BYO or empty.");
        lines.push({
            source,
            line_ref,
            revision: Number(revision),
            source_booking_id: booking,
            service_date: day,
            code,
            // An empty cell means that the source does not say. It is never zero.
            amount_minor,
            currency: currency || null,
            ownership: (ownership || null),
        });
    }
    return lines;
}
