/**
 * Contract metadata extraction.
 *
 * Given a contract document (PDF or DOCX bytes), runs the user's LLM to
 * produce a strict JSON object with the structured fields the Contracts
 * feature stores. The result is best-effort — every field is optional and
 * the caller decides how to merge with any pre-existing user edits.
 */

import { extractPdfText } from "./chatTools";
import { extractDocxBodyText } from "./docxTrackedChanges";
import { completeText, type UserApiKeys } from "./llm";
import { getUserModelSettings } from "./userSettings";

export interface ContractExtractedFields {
    title: string | null;
    counterparty: string | null;
    contract_type: string | null;
    effective_date: string | null; // ISO yyyy-mm-dd
    expiry_date: string | null; // ISO yyyy-mm-dd
    value_amount: number | null;
    value_currency: string | null;
    summary: string | null;
    tags: string[];
}

export interface ContractExtractionResult {
    fields: ContractExtractedFields;
    model: string;
}

const EXTRACTION_SYSTEM_PROMPT = `You are a legal contract analyst. The user will paste the full text of a contract. Return ONLY a single JSON object with this exact shape — no markdown, no commentary:

{
  "title": string | null,
  "counterparty": string | null,
  "contract_type": string | null,
  "effective_date": "YYYY-MM-DD" | null,
  "expiry_date": "YYYY-MM-DD" | null,
  "value_amount": number | null,
  "value_currency": string | null,
  "summary": string | null,
  "tags": string[]
}

Rules:
- "title": A short descriptive name for the contract, derived from the document. Prefer the contract's own title; otherwise something like "{Counterparty} {Type}".
- "counterparty": The party the user is contracting WITH (not the user's own entity). If you cannot tell, use the most prominently named non-template party.
- "contract_type": One of "NDA", "MSA", "SOW", "Employment", "Service Agreement", "License", "Lease", "Purchase Order", "Partnership", "Other".
- "effective_date" / "expiry_date": ISO date strings only. Use null if the document states "perpetual" or does not state a date.
- "value_amount" / "value_currency": Single primary monetary value, e.g. annual fee or contract value. ISO 4217 currency code for currency. null if not stated.
- "summary": 1-2 plain-English sentences describing what the contract is for. No headings, no bullet points.
- "tags": 0-5 short lowercase tags useful for filtering (e.g. ["confidentiality", "us-law", "renewable"]). Never include the counterparty or type as a tag.

If a field cannot be determined, use null (or [] for tags). Do not invent values.`;

const MAX_TEXT_CHARS = 60_000;

const STATUSES = new Set([
    "draft",
    "active",
    "expired",
    "terminated",
    "archived",
]);

function emptyResult(model: string): ContractExtractionResult {
    return {
        model,
        fields: {
            title: null,
            counterparty: null,
            contract_type: null,
            effective_date: null,
            expiry_date: null,
            value_amount: null,
            value_currency: null,
            summary: null,
            tags: [],
        },
    };
}

function isIsoDate(value: unknown): value is string {
    return (
        typeof value === "string" &&
        /^\d{4}-\d{2}-\d{2}$/.test(value) &&
        !Number.isNaN(Date.parse(value))
    );
}

function coerceFields(raw: unknown): ContractExtractedFields {
    const out: ContractExtractedFields = {
        title: null,
        counterparty: null,
        contract_type: null,
        effective_date: null,
        expiry_date: null,
        value_amount: null,
        value_currency: null,
        summary: null,
        tags: [],
    };
    if (!raw || typeof raw !== "object") return out;
    const r = raw as Record<string, unknown>;

    const pickString = (key: keyof ContractExtractedFields): string | null => {
        const v = r[key];
        if (typeof v !== "string") return null;
        const trimmed = v.trim();
        return trimmed.length === 0 ? null : trimmed;
    };

    out.title = pickString("title");
    out.counterparty = pickString("counterparty");
    out.contract_type = pickString("contract_type");
    out.value_currency = pickString("value_currency");
    out.summary = pickString("summary");

    if (isIsoDate(r.effective_date)) out.effective_date = r.effective_date;
    if (isIsoDate(r.expiry_date)) out.expiry_date = r.expiry_date;

    if (typeof r.value_amount === "number" && Number.isFinite(r.value_amount)) {
        out.value_amount = r.value_amount;
    } else if (typeof r.value_amount === "string") {
        const parsed = Number.parseFloat(r.value_amount.replace(/[, $]/g, ""));
        if (Number.isFinite(parsed)) out.value_amount = parsed;
    }

    if (Array.isArray(r.tags)) {
        out.tags = r.tags
            .filter((t): t is string => typeof t === "string")
            .map((t) => t.trim().toLowerCase())
            .filter((t) => t.length > 0 && t.length <= 40)
            .slice(0, 5);
    }

    return out;
}

function stripCodeFences(raw: string): string {
    return raw
        .replace(/^```(?:json)?\n?/i, "")
        .replace(/\n?```\s*$/, "")
        .trim();
}

function findJsonObject(raw: string): string {
    const start = raw.indexOf("{");
    const end = raw.lastIndexOf("}");
    if (start === -1 || end === -1 || end <= start) return raw;
    return raw.slice(start, end + 1);
}

export async function extractContractTextFromBuffer(
    buffer: Buffer,
    fileType: string,
): Promise<string> {
    const type = fileType.toLowerCase();
    if (type === "pdf") {
        const arrayBuffer = buffer.buffer.slice(
            buffer.byteOffset,
            buffer.byteOffset + buffer.byteLength,
        ) as ArrayBuffer;
        return extractPdfText(arrayBuffer);
    }
    if (type === "docx" || type === "doc") {
        return extractDocxBodyText(buffer);
    }
    throw new Error(`Unsupported file type for contract extraction: ${type}`);
}

export async function extractContractFields(params: {
    userId: string;
    text: string;
    apiKeys?: UserApiKeys;
    model?: string;
}): Promise<ContractExtractionResult> {
    const settings = params.apiKeys
        ? null
        : await getUserModelSettings(params.userId);
    const apiKeys = params.apiKeys ?? settings!.api_keys;
    const model = params.model ?? settings?.tabular_model ?? "";
    if (!model) {
        return emptyResult("");
    }

    const trimmed = params.text.slice(0, MAX_TEXT_CHARS);
    if (trimmed.trim().length === 0) {
        return emptyResult(model);
    }

    let raw: string;
    try {
        raw = await completeText({
            model,
            systemPrompt: EXTRACTION_SYSTEM_PROMPT,
            user: `Contract text:\n\n${trimmed}`,
            maxTokens: 800,
            apiKeys,
        });
    } catch (err) {
        throw new Error(
            `LLM call failed: ${err instanceof Error ? err.message : String(err)}`,
        );
    }

    let parsed: unknown;
    try {
        parsed = JSON.parse(findJsonObject(stripCodeFences(raw)));
    } catch {
        // If the model produced unparseable JSON, return an empty result rather
        // than failing the whole upload — the user can still edit fields.
        return emptyResult(model);
    }

    return { model, fields: coerceFields(parsed) };
}

export function normalizeStatus(value: unknown): string | undefined {
    if (typeof value !== "string") return undefined;
    const lower = value.trim().toLowerCase();
    return STATUSES.has(lower) ? lower : undefined;
}
