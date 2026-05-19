/**
 * Contract metadata extraction.
 *
 * Strategy: run the built-in **Commercial Agreement Review** workflow
 * (`builtin-commercial-agreement`, 18 columns: Parties, Scope, Effective
 * Date, Term, Renewal, Pricing, Estimated Contract Value, Governing Law,
 * etc.) against the uploaded contract using the same per-cell LLM logic
 * as Tabular Reviews. We persist the full analysis on the contract row
 * (`contracts.analysis`) and also map a handful of columns onto the
 * structured fields the contracts table uses for sorting/filtering
 * (counterparty, contract_type, effective_date, value_amount,
 * value_currency, summary, tags).
 *
 * Mapping rules:
 *   - `counterparty`  : derived from the Parties bulleted list.
 *   - `contract_type` : "Commercial Agreement" (always — every contract
 *                       uploaded into Contracts is run through this
 *                       workflow). Users can edit this in the detail form.
 *   - `effective_date`: parsed from the Effective Date cell
 *                       (DD Month YYYY → ISO).
 *   - `value_amount`  : parsed from the Estimated Contract Value cell
 *                       (e.g. "$1,234.56" → 1234.56).
 *   - `value_currency`: the ISO code (or symbol-derived guess) from the
 *                       same cell.
 *   - `summary`       : the Scope of Work cell summary.
 *   - `tags`          : auto-derived from the Governing Law cell and any
 *                       red/yellow-flagged columns (lower-cased,
 *                       deduped, ≤5).
 *
 * All mappings are conservative: a field is only written if we could
 * derive a confident value. User edits later via PATCH /contracts/:id
 * are never overwritten by a subsequent re-extraction (see
 * `contracts.ts` for the merge logic).
 */

import {
    COMMERCIAL_AGREEMENT_COLUMN_INDEX,
    COMMERCIAL_AGREEMENT_REVIEW,
} from "./builtinTabularWorkflows";
import { loadActiveVersion } from "./documentVersions";
import { downloadFile } from "./storage";
import { createServerSupabase } from "./supabase";
import {
    extractDocumentMarkdown,
    queryTabularAllColumns,
    type TabularCellResult,
    type TabularColumn,
} from "./tabularExtract";
import { type UserApiKeys } from "./llm";
import { getUserModelSettings } from "./userSettings";

// ---------------------------------------------------------------------------
// Types persisted on contracts.analysis
// ---------------------------------------------------------------------------

export interface ContractAnalysisColumn extends TabularCellResult {
    index: number;
    name: string;
    format?: string;
}

export interface ContractAnalysis {
    workflow_id: string;
    workflow_title: string;
    model: string;
    generated_at: string;
    columns: ContractAnalysisColumn[];
}

export interface ContractDerivedFields {
    counterparty: string | null;
    contract_type: string | null;
    effective_date: string | null;
    value_amount: number | null;
    value_currency: string | null;
    summary: string | null;
    tags: string[];
}

export interface ContractExtractionResult {
    analysis: ContractAnalysis;
    derived: ContractDerivedFields;
}

// ---------------------------------------------------------------------------
// Citation stripping
// ---------------------------------------------------------------------------

/**
 * Strip `[[page:N||quote:...]]` and `[[...]]` markers so a cell summary
 * is usable as plain text in a table view. Leaves the original cell on
 * `analysis` untouched so the UI can still render rich citations.
 */
export function stripCitations(input: string): string {
    return input
        .replace(/\[\[page:\d+\|\|(?:quote:)?[^\]]*\]\]/gi, "")
        .replace(/\[\[([^\]]+)\]\]/g, "$1")
        .replace(/\s+/g, " ")
        .trim();
}

// ---------------------------------------------------------------------------
// Field derivation helpers
// ---------------------------------------------------------------------------

const MONTHS: Record<string, number> = {
    january: 1,
    february: 2,
    march: 3,
    april: 4,
    may: 5,
    june: 6,
    july: 7,
    august: 8,
    september: 9,
    october: 10,
    november: 11,
    december: 12,
    jan: 1,
    feb: 2,
    mar: 3,
    apr: 4,
    jun: 6,
    jul: 7,
    aug: 8,
    sep: 9,
    sept: 9,
    oct: 10,
    nov: 11,
    dec: 12,
};

/**
 * Parse a date cell summary into an ISO `YYYY-MM-DD`. The workflow prompt
 * asks for "DD Month YYYY", but real-world output frequently includes
 * citations or extra words ("Effective Date: 1 January 2024 [[page:1...]]")
 * so we look for the first date-shaped substring.
 */
export function parseEffectiveDate(value: string): string | null {
    const cleaned = stripCitations(value);

    // ISO already?
    const iso = cleaned.match(/(\d{4})-(\d{2})-(\d{2})/);
    if (iso) {
        const [, y, m, d] = iso;
        if (
            Number(m) >= 1 &&
            Number(m) <= 12 &&
            Number(d) >= 1 &&
            Number(d) <= 31
        ) {
            return `${y}-${m}-${d}`;
        }
    }

    // "1 January 2024" / "1st January 2024" / "Jan 1 2024" / "January 1, 2024"
    const dmy = cleaned.match(
        /(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\.?\s+(\d{4})/,
    );
    if (dmy) {
        const month = MONTHS[dmy[2].toLowerCase()];
        if (month) {
            const day = Number(dmy[1]);
            const year = Number(dmy[3]);
            if (day >= 1 && day <= 31) {
                return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
            }
        }
    }
    const mdy = cleaned.match(
        /([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})/,
    );
    if (mdy) {
        const month = MONTHS[mdy[1].toLowerCase()];
        if (month) {
            const day = Number(mdy[2]);
            const year = Number(mdy[3]);
            if (day >= 1 && day <= 31) {
                return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
            }
        }
    }

    return null;
}

const CURRENCY_SYMBOLS: Record<string, string> = {
    $: "USD",
    "£": "GBP",
    "€": "EUR",
    "¥": "JPY",
    "₹": "INR",
};

const CURRENCY_CODES = new Set([
    "USD",
    "GBP",
    "EUR",
    "JPY",
    "AUD",
    "CAD",
    "CHF",
    "CNY",
    "SEK",
    "NZD",
    "MXN",
    "SGD",
    "HKD",
    "NOK",
    "DKK",
    "INR",
    "BRL",
    "ZAR",
    "PLN",
    "CZK",
]);

/**
 * Parse a monetary cell summary like "$1,234.56" / "EUR 250,000" /
 * "approximately USD 2.5 million" into `{ amount, currency }`. Returns
 * nulls when nothing recognizable is found.
 */
export function parseMonetary(
    value: string,
): { amount: number | null; currency: string | null } {
    const cleaned = stripCitations(value);
    if (!cleaned || /not\s+found|not\s+addressed/i.test(cleaned)) {
        return { amount: null, currency: null };
    }

    let currency: string | null = null;

    const codeMatch = cleaned.toUpperCase().match(/\b([A-Z]{3})\b/);
    if (codeMatch && CURRENCY_CODES.has(codeMatch[1])) {
        currency = codeMatch[1];
    }
    if (!currency) {
        for (const [symbol, code] of Object.entries(CURRENCY_SYMBOLS)) {
            if (cleaned.includes(symbol)) {
                currency = code;
                break;
            }
        }
    }

    // Find a number; support "1,234.56", "1.234,56" (european), "2.5 million".
    const numMatch = cleaned.match(
        /([0-9]+(?:[.,][0-9]{3})*(?:[.,][0-9]+)?)\s*(million|billion|thousand|m|bn|k)?/i,
    );
    if (!numMatch) return { amount: null, currency };

    let raw = numMatch[1];
    const multiplier = (numMatch[2] ?? "").toLowerCase();

    // Normalize "1,234.56" or "1.234,56" → "1234.56"
    if (/,/.test(raw) && /\./.test(raw)) {
        if (raw.lastIndexOf(",") > raw.lastIndexOf(".")) {
            // European: . is thousands, , is decimal
            raw = raw.replace(/\./g, "").replace(/,/, ".");
        } else {
            // US: , is thousands
            raw = raw.replace(/,/g, "");
        }
    } else if (/,/.test(raw) && !/\./.test(raw)) {
        // Could be thousands (1,234) or decimal (1,5). Use heuristic: more
        // than one comma OR comma followed by 3 digits → thousands.
        if ((raw.match(/,/g) ?? []).length > 1 || /,\d{3}(\D|$)/.test(raw)) {
            raw = raw.replace(/,/g, "");
        } else {
            raw = raw.replace(/,/, ".");
        }
    }

    let amount = Number.parseFloat(raw);
    if (!Number.isFinite(amount)) return { amount: null, currency };

    if (multiplier === "million" || multiplier === "m") amount *= 1_000_000;
    else if (multiplier === "billion" || multiplier === "bn")
        amount *= 1_000_000_000;
    else if (multiplier === "thousand" || multiplier === "k") amount *= 1_000;

    return { amount, currency };
}

/**
 * Pull a counterparty name out of the Parties bulleted list. The prompt
 * asks for each party's "full legal name, jurisdiction of incorporation,
 * and their role". We can't know which of the two-plus parties is the
 * USER's entity, so we just take the second listed party — in practice
 * the user's own entity tends to come first in legal drafts. This is a
 * best-effort default; users override via the detail form.
 */
export function parseCounterparty(value: string): string | null {
    const cleaned = stripCitations(value);
    if (!cleaned) return null;

    const lines = cleaned
        .split(/\n+/)
        .map((l) => l.replace(/^\s*[*\-•]\s+/, "").trim())
        .filter((l) => l.length > 0);

    if (lines.length === 0) return null;

    const target = lines.length >= 2 ? lines[1] : lines[0];

    // The bullet typically reads "Acme Corp., a Delaware corporation, as
    // Supplier" — strip everything after the first comma to get the name.
    const name = target.split(",")[0]?.trim();
    if (!name) return null;
    return name.length > 200 ? name.slice(0, 200) : name;
}

// ---------------------------------------------------------------------------
// Derivation pipeline
// ---------------------------------------------------------------------------

export function deriveContractFields(
    analysis: ContractAnalysis,
): ContractDerivedFields {
    const byIndex = new Map(analysis.columns.map((c) => [c.index, c]));

    const parties = byIndex.get(COMMERCIAL_AGREEMENT_COLUMN_INDEX.PARTIES);
    const scope = byIndex.get(COMMERCIAL_AGREEMENT_COLUMN_INDEX.SCOPE);
    const effective = byIndex.get(
        COMMERCIAL_AGREEMENT_COLUMN_INDEX.EFFECTIVE_DATE,
    );
    const value = byIndex.get(
        COMMERCIAL_AGREEMENT_COLUMN_INDEX.ESTIMATED_VALUE,
    );
    const governing = byIndex.get(
        COMMERCIAL_AGREEMENT_COLUMN_INDEX.GOVERNING_LAW,
    );

    const counterparty = parties ? parseCounterparty(parties.summary) : null;
    const effectiveDate = effective
        ? parseEffectiveDate(effective.summary)
        : null;
    const monetary = value
        ? parseMonetary(value.summary)
        : { amount: null, currency: null };
    const summary = scope ? stripCitations(scope.summary).slice(0, 600) : null;

    const tags: string[] = [];
    if (governing) {
        const gov = stripCitations(governing.summary).toLowerCase();
        const matchJurisdiction = gov.match(
            /\b(delaware|new york|california|texas|english|english law|england|wales|singapore|hong kong|netherlands|german|france|french|swiss|swedish|australian|canadian|scottish)\b/,
        );
        if (matchJurisdiction) tags.push(matchJurisdiction[1].toLowerCase());
    }
    // Surface anything the model flagged red/yellow as a "review-needed" tag,
    // so users can filter for contracts with concerning clauses.
    for (const col of analysis.columns) {
        if (col.flag === "red") {
            tags.push(`risk: ${col.name.toLowerCase()}`);
        } else if (col.flag === "yellow") {
            tags.push(`review: ${col.name.toLowerCase()}`);
        }
    }
    const dedupedTags = Array.from(new Set(tags))
        .map((t) => t.trim().toLowerCase())
        .filter((t) => t.length > 0 && t.length <= 50)
        .slice(0, 5);

    return {
        counterparty,
        contract_type: "Commercial Agreement",
        effective_date: effectiveDate,
        value_amount: monetary.amount,
        value_currency: monetary.currency,
        summary,
        tags: dedupedTags,
    };
}

// ---------------------------------------------------------------------------
// Top-level entry point: load doc, run workflow, derive fields.
// ---------------------------------------------------------------------------

export async function runCommercialAgreementReview(params: {
    documentId: string;
    userId: string;
    apiKeys?: UserApiKeys;
    model?: string;
}): Promise<ContractExtractionResult> {
    const db = createServerSupabase();

    const { data: doc } = await db
        .from("documents")
        .select("id, filename, file_type")
        .eq("id", params.documentId)
        .single();
    if (!doc) throw new Error("Document not found");

    const active = await loadActiveVersion(params.documentId, db);
    if (!active) throw new Error("Document has no active version");

    const raw = await downloadFile(active.storage_path);
    if (!raw) throw new Error("Document file missing in storage");

    const markdown = await extractDocumentMarkdown(
        raw,
        (doc.file_type as string) ?? "",
    );
    if (!markdown.trim()) {
        throw new Error("Document produced no extractable text");
    }

    const settings = params.apiKeys
        ? null
        : await getUserModelSettings(params.userId, db);
    const apiKeys = params.apiKeys ?? settings!.api_keys;
    const model = params.model ?? settings?.tabular_model ?? "";
    if (!model) throw new Error("No LLM model configured for user");

    const columns: TabularColumn[] = COMMERCIAL_AGREEMENT_REVIEW.columns;
    const results = new Map<number, TabularCellResult>();

    await queryTabularAllColumns({
        model,
        filename: (doc.filename as string) ?? "Contract",
        documentText: markdown,
        columns,
        apiKeys,
        onResult: (columnIndex, result) => {
            results.set(columnIndex, result);
        },
    });

    const analysisColumns: ContractAnalysisColumn[] = columns.map((col) => {
        const cell =
            results.get(col.index) ??
            ({
                summary: "Not addressed",
                flag: "grey" as const,
                reasoning: "",
            } satisfies TabularCellResult);
        return {
            index: col.index,
            name: col.name,
            format: col.format,
            summary: cell.summary,
            flag: cell.flag,
            reasoning: cell.reasoning,
        };
    });

    const analysis: ContractAnalysis = {
        workflow_id: COMMERCIAL_AGREEMENT_REVIEW.id,
        workflow_title: COMMERCIAL_AGREEMENT_REVIEW.title,
        model,
        generated_at: new Date().toISOString(),
        columns: analysisColumns,
    };

    return {
        analysis,
        derived: deriveContractFields(analysis),
    };
}
