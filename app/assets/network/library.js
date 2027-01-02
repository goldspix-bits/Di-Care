import { freshness, missingFrom } from "./figures.js";
export const AREAS = {
    journey: "Patients and journey",
    clinical: "Clinical quality",
    people: "People at work",
    safety: "Water and machines",
    supply: "Supplies",
    money: "Money",
};
export const STATES = {
    counted: "Counted from the records",
    typed: "Typed once a month",
    partly: "Data there, no figure yet",
    none: "Not measured yet",
};
const digits = (value, most) => value.toLocaleString(undefined, { maximumFractionDigits: most });
const percent = (value) => `${digits(value, 1)}%`;
const whole = (value) => digits(value, 0);
const hours = (value) => `${digits(value, 1)} h`;
const seen = (one, part, all) => one.care.centres ? [part, all] : null;
const rate = (part, all) => ({
    parts: (one) => seen(one, part(one.care), all(one.care)),
    scale: 100,
    show: percent,
});
// Drawn against 100 percent. A small rate would be too flat for that.
const share = (part, all) => ({ ...rate(part, all), top: 100 });
const typed = (part, all) => {
    return ({ typed: totals }) => {
        const [a, b] = [totals?.[part], all ? totals?.[all] : 1];
        return a == null || b == null ? null : [a, b];
    };
};
const cash = (column, currency) => {
    return ({ figures }) => {
        const found = figures.money.find((one) => one.currency === currency);
        return found ? [found[column], found.expected_minor] : null;
    };
};
const RECORDS = "The records of each session";
const FORM = "The monthly form of the centre. Nobody checks it against records";
/** Every measure, also those that nobody can answer today. */
export function library(currency) {
    return [
        {
            code: "came",
            area: "journey",
            state: "counted",
            name: "Booked sessions that took place",
            what: "How reliably a booked patient gets dialysis on that day.",
            formula: "Sessions delivered ÷ sessions booked",
            owner: "Centre manager",
            review: "Every week",
            from: RECORDS,
            better: "more",
            ...share((c) => c.delivered, (c) => c.booked),
        },
        {
            code: "missed",
            area: "journey",
            state: "counted",
            name: "Sessions that the patient missed",
            what: "The nurse records it with a reason. Only the kind of reason is shown here.",
            formula: "Sessions missed ÷ sessions booked",
            owner: "Centre manager",
            review: "Every week",
            from: RECORDS,
            better: "less",
            ...rate((c) => c.missed, (c) => c.booked),
        },
        {
            code: "people_missed",
            area: "journey",
            state: "counted",
            name: "Patients who missed at least one session",
            what: "Many patients who miss one need another answer than a few who miss many.",
            formula: "Patients with a missed session ÷ patients with a booking in the period",
            owner: "Centre manager",
            review: "Every month",
            from: RECORDS,
            monthly: true,
            better: "less",
            ...share((c) => c.patients_missed, (c) => c.patients),
        },
        {
            code: "three_a_week",
            area: "journey",
            state: "counted",
            name: "Patients booked three times a week or more",
            what: "What was booked, and not what a doctor prescribed.",
            formula: "Patients with three or more bookings in a full week ÷ patients with a booking in it",
            owner: "Medical director",
            review: "Every month",
            from: RECORDS,
            ...share((c) => c.patient_weeks_three, (c) => c.patient_weeks),
        },
        {
            code: "followed",
            area: "journey",
            state: "counted",
            name: "Lost sessions with somebody to follow up",
            what: "Lost means missed, shortened or cancelled.",
            formula: "Lost sessions with a follow-up ÷ lost sessions",
            owner: "Centre manager",
            review: "Every week",
            from: RECORDS,
            better: "more",
            ...share((c) => c.followed, (c) => c.lost),
        },
        {
            code: "closed_in_time",
            area: "journey",
            state: "counted",
            name: "Lost sessions settled in time",
            what: "The follow-up was closed before the time that the centre set for it.",
            formula: "Follow-ups closed in time ÷ lost sessions",
            owner: "Centre manager",
            review: "Every week",
            from: RECORDS,
            better: "more",
            ...share((c) => c.closed_in_time, (c) => c.lost),
        },
        {
            code: "complaints",
            area: "journey",
            state: "typed",
            name: "Complaints of the month that are closed",
            what: "A centre with no complaint at all may only lack a way to complain.",
            formula: "Complaints closed ÷ complaints received in the month",
            owner: "Centre manager",
            review: "Every month",
            from: FORM,
            better: "more",
            parts: typed("complaints_closed", "complaints"),
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "wait",
            area: "journey",
            state: "none",
            name: "Wait for the first session",
            what: "Days from the referral of a new patient to the first session.",
            formula: "Middle value of the days between the two dates",
            owner: "Centre manager",
            review: "Every month",
            from: "Nothing records a referral",
            gap: {
                urgency: 2,
                why: "Nobody sees patients who give up before they start.",
                first: "Record the date of each referral when a patient is first booked.",
            },
        },
        {
            code: "survey",
            area: "journey",
            state: "none",
            name: "What patients say about their care",
            what: "A short survey in the language of the patient, with the share that answered.",
            formula: "Answers to each question, and answers ÷ surveys given",
            owner: "Head of patient services",
            review: "Every three months",
            from: "There is no survey",
            gap: {
                urgency: 3,
                why: "Complaints show only the patients who dare to complain.",
                first: "Choose five questions and try them at one centre.",
            },
        },
        {
            code: "four_hours",
            area: "clinical",
            state: "counted",
            name: "Sessions of at least four hours",
            what: "From the recorded start to the recorded end.",
            formula: "Sessions of 240 minutes or more ÷ sessions with a start and an end",
            owner: "Medical director",
            review: "Every week",
            from: RECORDS,
            better: "more",
            ...share((c) => c.four_hours, (c) => c.timed),
        },
        {
            code: "shortened",
            area: "clinical",
            state: "counted",
            name: "Sessions that ended early",
            what: "The nurse ended the session as shortened, with a reason.",
            formula: "Shortened sessions ÷ sessions delivered",
            owner: "Medical director",
            review: "Every week",
            from: RECORDS,
            better: "less",
            ...rate((c) => c.shortened, (c) => c.delivered),
        },
        {
            code: "adequacy",
            area: "clinical",
            state: "typed",
            name: "Patients whose dialysis cleans well enough",
            what: "Kt/V compares the cleaned blood with the size of the body.",
            formula: "Patients with a Kt/V above 1.4 ÷ patients with a result",
            owner: "Medical director",
            review: "Every month",
            from: FORM,
            better: "more",
            parts: typed("adequacy_met", "adequacy_tested"),
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "haemoglobin",
            area: "clinical",
            state: "typed",
            name: "Patients with haemoglobin in range",
            what: "From 10 to 12 g/dL, as in the indicators of the national programme.",
            formula: "Patients in range ÷ patients with a result",
            owner: "Medical director",
            review: "Every month",
            from: FORM,
            better: "more",
            parts: typed("haemoglobin_met", "haemoglobin_tested"),
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "catheters",
            area: "clinical",
            state: "typed",
            name: "Patients who use a catheter",
            what: "A fistula is safer for most patients on regular dialysis.",
            formula: "Patients with a catheter ÷ patients on regular dialysis",
            owner: "Medical director",
            review: "Every month",
            from: FORM,
            better: "less",
            parts: typed("catheter_patients", "patients"),
            scale: 100,
            show: percent,
        },
        {
            code: "infections",
            area: "clinical",
            state: "typed",
            name: "Bloodstream infections for 1,000 catheter days",
            what: "Each day of each patient with a catheter is one catheter day.",
            formula: "Infections from a catheter ÷ catheter days × 1,000",
            owner: "Infection control lead",
            review: "Every month, and each case at once",
            from: FORM,
            better: "less",
            parts: typed("infections", "catheter_days"),
            scale: 1000,
            show: (value) => digits(value, 2),
        },
        {
            code: "admissions",
            area: "clinical",
            state: "typed",
            name: "Hospital stays for 100 patients",
            what: "All admissions, planned or not. It is not adjusted for illness.",
            formula: "Admissions in the month ÷ patients on regular dialysis × 100",
            owner: "Medical director",
            review: "Every month",
            from: FORM,
            better: "less",
            parts: typed("admissions", "patients"),
            scale: 100,
            show: (value) => digits(value, 1),
        },
        {
            code: "deaths",
            area: "clinical",
            state: "typed",
            name: "Deaths",
            what: "A number to review case by case. Small numbers cannot rank a centre.",
            formula: "Patients who died in the month",
            owner: "Medical director",
            review: "Each case at once",
            from: FORM,
            parts: typed("deaths"),
            show: whole,
        },
        {
            code: "complications",
            area: "clinical",
            state: "typed",
            name: "Sessions with a serious complication",
            what: "Such as a large fall in blood pressure, bleeding or a transfer to hospital.",
            formula: "Sessions with one, for 1,000 sessions delivered in the month",
            owner: "Medical director",
            review: "Every month",
            from: FORM,
            better: "less",
            parts: ({ typed: totals, care }) => totals?.complications == null || !care.delivered
                ? null
                : [totals.complications, care.delivered],
            scale: 1000,
            show: (value) => digits(value, 1),
        },
        {
            code: "prescribed",
            area: "clinical",
            state: "none",
            name: "Care given as prescribed",
            what: "Length and number of sessions against what the doctor ordered.",
            formula: "Sessions as prescribed ÷ sessions prescribed",
            owner: "Medical director",
            review: "Every week",
            from: "No prescription is recorded",
            gap: {
                urgency: 1,
                why: "A booking is not an order. Too little care can look complete.",
                first: "Let the medical director decide which parts of a prescription to record.",
            },
        },
        {
            code: "laboratory",
            area: "clinical",
            state: "none",
            name: "Laboratory results that arrive and are acted on",
            what: "From the sample to the decision of a doctor.",
            formula: "Results seen in time ÷ tests ordered",
            owner: "Medical director",
            review: "Every month",
            from: "Laboratory results stay outside the system",
            gap: {
                urgency: 2,
                why: "A critical result that nobody sees can harm a patient.",
                first: "Agree which results are critical, and who is told.",
            },
        },
        {
            code: "staffing",
            area: "people",
            state: "counted",
            name: "Staff who came, of those needed",
            what: "The nurse counts people before the shift. Their roles are not recorded.",
            formula: "People present ÷ people needed, over all counted shifts",
            owner: "Head of nursing",
            review: "Every week",
            from: "The check before each shift",
            better: "more",
            ...share((c) => c.staff_present, (c) => c.staff_needed),
        },
        {
            code: "shifts_short",
            area: "people",
            state: "counted",
            name: "Shifts short of staff",
            what: "Fewer people came than the shift needed.",
            formula: "Shifts with too few people ÷ shifts that were counted",
            owner: "Head of nursing",
            review: "Every week",
            from: "The check before each shift",
            better: "less",
            ...rate((c) => c.shifts_short, (c) => c.shifts_counted),
        },
        {
            code: "shifts_counted",
            area: "people",
            state: "counted",
            name: "Shifts with a staff count",
            what: "Without a count, nobody knows whether the shift was short.",
            formula: "Shifts with a count ÷ shifts with a booking",
            owner: "Head of nursing",
            review: "Every week",
            from: "The check before each shift",
            better: "more",
            ...share((c) => c.shifts_counted, (c) => c.shifts),
        },
        {
            code: "training",
            area: "people",
            state: "typed",
            name: "Clinical staff with training up to date",
            what: "Infection control, machines, emergencies and privacy.",
            formula: "Staff with all required training ÷ clinical staff",
            owner: "Head of nursing",
            review: "Every month",
            from: FORM,
            better: "more",
            parts: typed("staff_trained", "staff"),
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "roles",
            area: "people",
            state: "none",
            name: "The right roles in each shift",
            what: "Technicians and nurses for the number of machines in use.",
            formula: "Shifts with each required role ÷ shifts",
            owner: "Head of nursing",
            review: "Every week",
            from: "A shift counts people without their role",
            gap: {
                urgency: 2,
                why: "Enough people can still mean no trained technician.",
                first: "Count technicians and nurses apart in the check before a shift.",
            },
        },
        {
            code: "water_days",
            area: "safety",
            state: "counted",
            name: "Days of care with every water check",
            what: "Each check of each water loop has a reading on that day.",
            formula: "Days with every reading ÷ days with a delivered session",
            owner: "Water technician",
            review: "Every day",
            from: "Readings of the water loops",
            better: "more",
            ...share((c) => c.water_days, (c) => c.care_days),
        },
        {
            code: "water_over",
            area: "safety",
            state: "counted",
            name: "Water readings over the limit",
            what: "Such a reading puts the loop on hold, and no session can start.",
            formula: "Readings over the limit of the centre",
            owner: "Water technician",
            review: "Each case at once",
            from: "Readings of the water loops",
            better: "less",
            parts: (one) => seen(one, one.care.water_over, 1),
            show: whole,
        },
        {
            code: "lab_water",
            area: "safety",
            state: "typed",
            name: "Laboratory tests of the water that passed",
            what: "For bacteria and for endotoxin, by the limits of the laboratory.",
            formula: "Tests that passed in the month",
            owner: "Water technician",
            review: "Every month",
            from: FORM,
            better: "more",
            parts: typed("lab_water_passed"),
            show: whole,
        },
        {
            code: "availability",
            shared: true,
            area: "safety",
            state: "counted",
            name: "Time in which stations work",
            what: "On all hours of the calendar, not only while the centre is open.",
            formula: "1 − hours with a fault ÷ hours of all stations",
            owner: "Biomedical engineer",
            review: "Every week",
            from: "Faults and returns of the stations",
            better: "more",
            parts: ({ care }) => Number(care.station_hours)
                ? [
                    Math.max(0, Number(care.station_hours) - Number(care.fault_hours)),
                    Number(care.station_hours),
                ]
                : null,
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "repair",
            area: "safety",
            state: "counted",
            name: "Hours until a station is repaired",
            what: "From the fault until the station is back, for repairs that are finished.",
            formula: "Hours of finished repairs ÷ finished repairs",
            owner: "Biomedical engineer",
            review: "Every week",
            from: "Faults and returns of the stations",
            monthly: true,
            better: "less",
            parts: (one) => seen(one, Number(one.care.repair_hours), one.care.repairs),
            show: hours,
        },
        {
            code: "repairs_in_time",
            area: "safety",
            state: "counted",
            name: "Repairs finished in time",
            what: "Before the time that was set when the fault was reported.",
            formula: "Repairs finished in time ÷ finished repairs of stations",
            owner: "Biomedical engineer",
            review: "Every month",
            from: "Faults and returns of the stations",
            monthly: true,
            better: "more",
            parts: (one) => one.supply.repairs
                ? [one.supply.repairs_in_time, one.supply.repairs]
                : null,
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "release",
            area: "safety",
            state: "counted",
            name: "Hours until a water loop is released",
            what: "From the hold until somebody released the loop.",
            formula: "Hours of finished holds ÷ finished holds",
            owner: "Water technician",
            review: "Every month",
            from: "Holds and releases of the water loops",
            monthly: true,
            better: "less",
            parts: (one) => seen(one, Number(one.care.hold_hours), one.care.holds_released),
            show: hours,
        },
        {
            code: "uses_over_five",
            area: "safety",
            state: "counted",
            name: "Uses of a dialyzer after the fifth",
            what: "Each dialyzer has a label that counts its uses.",
            formula: "Uses with number 6 or higher",
            owner: "Medical director",
            review: "Every month",
            from: "Scans of the labels",
            better: "less",
            parts: (one) => seen(one, one.care.uses_over_five, 1),
            sure: (of) => of.some((one) => one.care.uses > 0) &&
                of.every(({ care, figures }) => !figures.unrecorded && (care.uses > 0 || !care.delivered)),
            show: whole,
        },
        {
            code: "scans",
            area: "supply",
            state: "counted",
            name: "Sessions with each dialyzer scanned",
            what: "A scan links the session to the dialyzer and its delivery.",
            formula: "Sessions with each dialyzer scanned ÷ sessions delivered",
            owner: "Centre manager",
            review: "Every week",
            from: "Scans of the labels",
            better: "more",
            parts: (one) => seen(one, one.figures.scanned, one.figures.delivered),
            scale: 100,
            show: percent,
            top: 100,
        },
        {
            code: "stock_short",
            area: "supply",
            state: "counted",
            name: "Days short of an essential item",
            what: "The stock at the start of the day did not cover its bookings. Essential is what every kit contains. A delivery on the same day does not count.",
            formula: "Days short ÷ days with a booking and a known stock",
            owner: "Purchasing lead",
            review: "Every week",
            from: "Deliveries, use, corrections, kits and bookings",
            monthly: true,
            better: "less",
            parts: (one) => one.supply.stock_days
                ? [one.supply.short_days, one.supply.stock_days]
                : null,
            scale: 100,
            show: percent,
        },
        {
            code: "expiry",
            area: "supply",
            state: "counted",
            name: "Stock that expires soon",
            what: "While there is time, stock that is not on hold can move to a busier centre.",
            formula: "Units and value that expire within 90 days, or already did",
            owner: "Purchasing lead",
            review: "Every month",
            from: "The expiry of each delivery, and the cost from the last count",
            page: "Stock and machines",
        },
        {
            code: "recall",
            area: "supply",
            state: "counted",
            name: "Sessions that used a recalled delivery",
            what: "A maker can recall a lot while patients still use it. The centre then looks up who they are.",
            formula: "Sessions whose kit or dialyzer came from the lot",
            owner: "Purchasing lead",
            review: "Every three months, as a drill",
            from: "The records link lot, dialyzer and session",
            page: "Stock and machines",
        },
        {
            code: "purchase",
            area: "supply",
            state: "none",
            name: "Deliveries on time and in full",
            what: "How well suppliers keep what was ordered.",
            formula: "Orders on time and complete ÷ orders due",
            owner: "Purchasing lead",
            review: "Every month",
            from: "Orders are not recorded, only deliveries",
            gap: {
                urgency: 3,
                why: "Late suppliers cause the days without stock.",
                first: "Record the date and amount of each order.",
            },
        },
        {
            code: "late_value",
            area: "money",
            state: "counted",
            name: "Value of care not invoiced in time",
            what: "Care at the agreed rates whose invoice is late.",
            formula: "Value without an invoice after the due day ÷ value of the care",
            owner: "Finance lead",
            review: "Every month",
            from: "Sessions, agreed rates and invoices",
            monthly: true,
            better: "less",
            parts: cash("late_minor", currency),
            scale: 100,
            show: percent,
        },
        {
            code: "under_value",
            area: "money",
            state: "counted",
            name: "Value invoiced too little",
            what: "Invoices below the agreed rate for the care that was given.",
            formula: "Sum of what is missing ÷ value of the care",
            owner: "Finance lead",
            review: "Every month",
            from: "Sessions, agreed rates and invoices",
            monthly: true,
            better: "less",
            parts: cash("under_minor", currency),
            scale: 100,
            show: percent,
        },
        {
            code: "over_value",
            area: "money",
            state: "counted",
            name: "Value invoiced too much",
            what: "Invoices above the agreed rate. A payer can ask for it back.",
            formula: "Sum of what is too much ÷ value of the care",
            owner: "Finance lead",
            review: "Every month",
            from: "Sessions, agreed rates and invoices",
            monthly: true,
            better: "less",
            parts: cash("over_minor", currency),
            scale: 100,
            show: percent,
        },
        {
            code: "expense_session",
            area: "money",
            state: "partly",
            name: "Cost of one session",
            what: "Staff, supplies, power and rent for each session.",
            formula: "All costs ÷ sessions delivered",
            owner: "Finance lead",
            review: "Every month",
            from: "Approved expenses are recorded. Pay and rent are not",
            gap: {
                urgency: 2,
                why: "Without the full cost, no price or contract can be judged.",
                first: "Agree which costs count, and type pay and rent once a month.",
            },
        },
        {
            code: "claims",
            area: "money",
            state: "none",
            name: "Claims accepted the first time",
            what: "Claims to a scheme or insurer, and the days until the money arrives.",
            formula: "Claims accepted at once ÷ claims decided",
            owner: "Finance lead",
            review: "Every month",
            from: "Files of a scheme can be read. They are not matched with claims",
            gap: {
                urgency: 2,
                why: "Refused claims are care that nobody paid for.",
                first: "Agree with one scheme which file shows its decisions.",
            },
        },
    ];
}
export const placeId = (one) => `${one.site_id}/${one.entity_id ?? ""}`;
/** Put the answers together. A centre that is missing in one of them is left out. */
export function combine(network, care, supply, money = null) {
    const places = network.centres.flatMap((one) => {
        const id = placeId(one);
        const other = care.centres.find((same) => placeId(same) === id);
        const stock = supply.centres.find((same) => placeId(same) === id);
        const paid = money?.centres.find((same) => placeId(same) === id) ?? null;
        if (!other || !stock || (money && !paid))
            return [];
        const at = (which) => network[which].map((period, n) => {
            // The day can change between the two answers.
            const at = (periods) => periods?.findIndex((same) => same.start === period.start) ?? -1;
            const m = at(care[which]);
            const figures = one.trend[which][n];
            const own = other.trend[which][m];
            const stored = stock.trend[which][at(supply[which])];
            return figures && own && stored
                ? {
                    figures,
                    care: own,
                    typed: which === "months" ? (other.typed[m]?.totals ?? null) : null,
                    supply: stored,
                    money: paid?.trend[which][at(money?.[which])] ?? null,
                }
                : undefined;
        });
        return [
            {
                id,
                name: one.name,
                supply: stock,
                money: paid,
                weeks: at("weeks"),
                months: at("months"),
            },
        ];
    });
    const answers = [network, care, supply, ...(money ? [money] : [])];
    const currencies = new Set(network.total.months
        .concat(network.total.weeks)
        .flatMap((one) => one.money.map((cash) => cash.currency)));
    return {
        network,
        care,
        supply,
        places,
        freshness: freshness(answers, places.length),
        missing: missingFrom(answers, places.length),
        uneven: 
        // Midnight can come between two answers, and with it a new week or month.
        new Set(answers.map((one) => [...one.weeks, ...one.months].map((period) => period.start).join())).size > 1 ||
            answers.some((one) => one.centres.length !== places.length) ||
            (answers.some((one) => one.oldest_at) &&
                new Set(answers.map((one) => one.as_of)).size > 1),
        as_of: answers.map((one) => one.as_of),
        currency: currencies.size === 1 ? [...currencies][0] : null,
    };
}
/** The figure of one centre, or of several. Null means that nobody knows. */
export function figure(kpi, of) {
    const parts = of.flatMap((one) => {
        const found = one && kpi.parts?.(one);
        return found ? [found] : [];
    });
    if (!parts.length)
        return null;
    const part = parts.reduce((sum, [a]) => sum + a, 0);
    const given = of.filter((one) => !!one);
    if (!part && kpi.sure && !kpi.sure(given))
        return null;
    if (kpi.scale === undefined && kpi.show !== hours)
        return part;
    const all = parts.reduce((sum, [, b]) => sum + b, 0);
    return all ? ((kpi.scale ?? 1) * part) / all : null;
}
/**
 * One figure for several places in one period. Two entities of one site can share a
 * station. The server counts it once in its total, so a sum of the entities is wrong.
 */
export function together(both, kpi, places, which, n) {
    const of = places.map((one) => one[which][n]);
    const sites = new Set(places.map((one) => one.id.split("/")[0]));
    if (!kpi.shared || sites.size === places.length)
        return figure(kpi, of);
    const { care } = both;
    const start = both.network[which][n]?.start;
    const total = care.total[which][care[which].findIndex((one) => one.start === start)];
    const known = of.find((one) => one);
    // The total holds every centre of that answer, so with fewer nobody knows.
    if (!total || !known || places.length !== care.centres.length)
        return null;
    return figure(kpi, [{ ...known, care: total }]);
}
export const shown = (kpi, value) => value === null ? "Unknown" : (kpi.show ?? whole)(value);
/** Typed totals exist only for months. Most of the rest is read by the week. */
export const spanOf = (kpi) => kpi.state === "typed" || kpi.monthly ? "months" : "weeks";
export function lastFull(both, which) {
    const periods = both.network[which];
    for (let n = periods.length - 1; n >= 0; n--)
        if (periods[n].complete)
            return n;
    return -1;
}
/** Every centre in the last full week or month. */
export function latest(both, kpi, back = 0) {
    const which = spanOf(kpi);
    const n = lastFull(both, which) - back;
    return both.places.map((one) => figure(kpi, [one[which][n]]));
}
export function latestOfAll(both, kpi, back = 0) {
    const which = spanOf(kpi);
    const n = lastFull(both, which) - back;
    return together(both, kpi, both.places, which, n);
}
