// Published figures, each read at its source on 25 December 2026. A page number is
// the one printed on the page. Nothing here is a target that this product sets.
export type Reference = {
  code: string;
  kind: "Government guideline" | "Model contract" | "Study";
  // What is measured, and the published figure.
  what: string;
  figure: string;
  source: string;
  link: string;
  // How far our own figure can be compared with it.
  fit: "same" | "close" | "context";
  caution: string;
  // The measure of ours that stands beside it, and the value that it should reach.
  kpi?: string;
  reach?: { value: number; side: "least" | "most" | "under" };
};

const PROGRAMME = {
  kind: "Government guideline",
  link: "https://nhsrcindia.org/sites/default/files/2026-07/Operational%20Guidelines%20for%20PMNDP.pdf",
} as const;
const guideline = (page: number): string =>
  `Ministry of Health & Family Welfare, guidelines of the national dialysis programme (PMNDP), 2026, page ${page}`;

export const REFERENCES: Reference[] = [
  {
    ...PROGRAMME,
    code: "four_hours",
    what: "Length of each session",
    figure: "At least 4 hours",
    source: guideline(15),
    fit: "same",
    caution:
      "The guideline is for centres of the national programme. A doctor can prescribe another length.",
    kpi: "four_hours",
    reach: { value: 100, side: "least" },
  },
  {
    ...PROGRAMME,
    code: "water_daily",
    what: "Dissolved solids in the water, before and after treatment",
    figure: "Every day",
    source: guideline(17),
    fit: "close",
    caution:
      "Our figure counts the checks that a centre set up. It does not ask for a reading before the treatment.",
    kpi: "water_days",
    reach: { value: 100, side: "least" },
  },
  {
    ...PROGRAMME,
    code: "water_lab",
    what: "Laboratory tests of the water for endotoxin and for bacteria",
    figure: "Each once a month",
    source: guideline(17),
    fit: "close",
    caution:
      "We count only tests that passed, and two can still be of the same kind.",
    kpi: "lab_water",
    reach: { value: 2, side: "least" },
  },
  {
    ...PROGRAMME,
    code: "uses",
    what: "Uses of one dialyzer",
    figure: "Not more than 5, for the same patient only",
    source: guideline(46),
    fit: "same",
    caution:
      "The fibre volume and the infection status can end the use earlier. The limit of the maker also counts.",
    kpi: "uses_over_five",
    reach: { value: 0, side: "most" },
  },
  {
    kind: "Model contract",
    link: "https://nhsrcindia.org/sites/default/files/FINAL%20DIALYSIS%20REVISED%20%2002%20MAR%2023.pdf",
    code: "uptime",
    what: "Time in which a machine works",
    figure: "90%, and never out for more than 7 days",
    source: "NHSRC, model bid document for dialysis services, 2023, page 23",
    fit: "close",
    caution:
      "It is a term of a contract, not what centres reach. We count stations on all hours of the calendar.",
    kpi: "availability",
    reach: { value: 90, side: "least" },
  },
  {
    ...PROGRAMME,
    code: "catheters",
    what: "Patients who use a catheter",
    figure: "Less than 7%",
    source: guideline(25),
    fit: "same",
    caution:
      "Centres that take many new patients have more catheters. The figure is typed by the centre.",
    kpi: "catheters",
    reach: { value: 7, side: "under" },
  },
  {
    kind: "Study",
    link: "https://pubmed.ncbi.nlm.nih.gov/39893520/",
    code: "adequacy",
    what: "Dialysis that cleans the blood well enough",
    figure: "81.08% of sessions at one hospital",
    source: "Pahari and Kumar, Kolkata, 251 patients, published 2025",
    fit: "context",
    caution:
      "The study counts sessions and cites a Kt/V above 1.2. Our totals count patients above 1.4, the level in the 2026 guideline.",
    kpi: "adequacy",
  },
  {
    kind: "Study",
    link: "https://pmc.ncbi.nlm.nih.gov/articles/PMC7132842/",
    code: "infections",
    what: "Bloodstream infections from catheters",
    figure: "0.36 for 1,000 catheter days at one hospital",
    source: "Mumbai, 40 infections in 109,929 catheter days, 2014 to 2018",
    fit: "context",
    caution:
      "The same paper quotes 5.37 to 6.5 from an earlier Indian study. One infection changes a small centre a lot.",
    kpi: "infections",
  },
  {
    kind: "Study",
    link: "https://doi.org/10.1053/j.ajkd.2018.04.019",
    code: "missed",
    what: "Patients who missed at least one session in 4 months",
    figure: "Below 1% in Italy and Japan, 24% in the United States",
    source: "DOPPS, 8,501 patients in 20 countries, 2012 to 2015",
    fit: "context",
    caution:
      "India was not reported on its own. Our figure covers one month, and it includes stays in hospital.",
    kpi: "people_missed",
  },
  {
    kind: "Study",
    link: "https://indianjnephrol.org/dialysis-practices-across-india-a-nationwide-study/",
    code: "weekly",
    what: "New patients with three sessions a week",
    figure: "46% of 1,039 patients",
    source: "Nationwide study, 30 centres in 7 states, from 2019",
    fit: "context",
    caution:
      "The study counts new patients. We count everybody with a booking.",
    kpi: "three_a_week",
  },
  {
    kind: "Study",
    link: "https://indianjnephrol.org/dialysis-practices-across-india-a-nationwide-study/",
    code: "size",
    what: "Sessions of a centre in a month",
    figure: "Under 1,000 at 17 of 30 centres",
    source: "Nationwide study, 30 centres in 7 states, from 2019",
    fit: "context",
    caution: "It says how large a centre is, and not how good.",
  },
  {
    ...PROGRAMME,
    code: "technicians",
    what: "Dialysis technicians in each shift",
    figure: "1 for 3 machines, or 1 for 4 with more than 6 machines",
    source: guideline(37),
    fit: "context",
    caution:
      "Our centres count people who came, without their role. The two cannot be compared yet.",
    kpi: "staffing",
  },
  {
    kind: "Study",
    link: "https://pmc.ncbi.nlm.nih.gov/articles/PMC11004392/",
    code: "survival",
    what: "Patients alive after 180 days",
    figure: "90% at the average centre, from 83% to 97%",
    source: "One private network in India, 193 centres, 2014 to 2019",
    fit: "context",
    caution:
      "Adjusted for age and illness, and counted from day 90. Our deaths of a month say nothing like it.",
  },
];
