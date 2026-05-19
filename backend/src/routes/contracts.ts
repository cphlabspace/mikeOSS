/**
 * /contracts — structured contract storage built on top of `documents`.
 *
 * Each contract row owns exactly one document. Upload pipes through the
 * same R2 keys, DOCX→PDF rendition, and `document_versions` history as
 * single-documents, then layers an LLM-driven metadata extraction on top.
 */

import { Router, type Request, type Response } from "express";
import { requireAuth } from "../middleware/auth";
import { createServerSupabase } from "../lib/supabase";
import { singleFileUpload } from "../lib/upload";
import {
    deleteFile,
    storageKey,
    uploadFile,
} from "../lib/storage";
import { convertedPdfKey, docxToPdf } from "../lib/convert";
import {
    runCommercialAgreementReview,
    type ContractAnalysis,
    type ContractDerivedFields,
} from "../lib/contractExtract";

const STATUSES = new Set([
    "draft",
    "active",
    "expired",
    "terminated",
    "archived",
]);

function normalizeStatus(value: unknown): string | undefined {
    if (typeof value !== "string") return undefined;
    const lower = value.trim().toLowerCase();
    return STATUSES.has(lower) ? lower : undefined;
}

export const contractsRouter = Router();

const ALLOWED_TYPES = new Set(["pdf", "docx", "doc"]);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

type ContractRow = {
    id: string;
    user_id: string;
    document_id: string;
    title: string;
    counterparty: string | null;
    contract_type: string | null;
    effective_date: string | null;
    expiry_date: string | null;
    value_amount: number | string | null;
    value_currency: string | null;
    status: string;
    summary: string | null;
    tags: string[];
    extraction_status: string;
    extraction_error: string | null;
    extraction_model: string | null;
    analysis: ContractAnalysis | null;
    created_at: string;
    updated_at: string;
};

function pickEditableFields(body: unknown): {
    update: Partial<{
        title: string;
        counterparty: string | null;
        contract_type: string | null;
        effective_date: string | null;
        expiry_date: string | null;
        value_amount: number | null;
        value_currency: string | null;
        status: string;
        summary: string | null;
        tags: string[];
    }>;
    invalid?: string;
} {
    if (!body || typeof body !== "object") return { update: {} };
    const b = body as Record<string, unknown>;
    const update: Record<string, unknown> = {};

    if (typeof b.title === "string") {
        const t = b.title.trim();
        if (t.length === 0) return { update, invalid: "title cannot be empty" };
        if (t.length > 200) return { update, invalid: "title too long" };
        update.title = t;
    }
    for (const key of [
        "counterparty",
        "contract_type",
        "value_currency",
        "summary",
    ] as const) {
        if (b[key] === null) {
            update[key] = null;
        } else if (typeof b[key] === "string") {
            update[key] = (b[key] as string).trim() || null;
        }
    }
    for (const key of ["effective_date", "expiry_date"] as const) {
        if (b[key] === null) {
            update[key] = null;
        } else if (typeof b[key] === "string") {
            const v = (b[key] as string).trim();
            if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) {
                return { update, invalid: `${key} must be YYYY-MM-DD or null` };
            }
            update[key] = v;
        }
    }
    if (b.value_amount === null) {
        update.value_amount = null;
    } else if (typeof b.value_amount === "number") {
        if (!Number.isFinite(b.value_amount)) {
            return { update, invalid: "value_amount must be finite or null" };
        }
        update.value_amount = b.value_amount;
    }
    if (typeof b.status === "string") {
        const normalized = normalizeStatus(b.status);
        if (!normalized) return { update, invalid: "invalid status" };
        update.status = normalized;
    }
    if (Array.isArray(b.tags)) {
        const tags = b.tags
            .filter((t): t is string => typeof t === "string")
            .map((t) => t.trim().toLowerCase())
            .filter((t) => t.length > 0 && t.length <= 40)
            .slice(0, 20);
        update.tags = tags;
    }

    return { update };
}

function shapeContract(row: ContractRow): ContractRow & {
    value_amount: number | null;
} {
    return {
        ...row,
        value_amount:
            row.value_amount === null || row.value_amount === undefined
                ? null
                : typeof row.value_amount === "string"
                  ? Number.parseFloat(row.value_amount)
                  : row.value_amount,
    };
}

/**
 * Run the Commercial Agreement Review workflow against the uploaded
 * contract, persist the full analysis on `contracts.analysis`, and
 * conservatively fill in any structured fields the user has not yet
 * edited. Designed to be called as a background job (`void`).
 */
async function runExtraction(params: {
    contractId: string;
    userId: string;
    documentId: string;
    filename: string;
}) {
    const { contractId, userId, documentId, filename } = params;
    const db = createServerSupabase();
    await db
        .from("contracts")
        .update({ extraction_status: "processing", extraction_error: null })
        .eq("id", contractId);

    try {
        const { data: existing } = await db
            .from("contracts")
            .select("*")
            .eq("id", contractId)
            .single();
        if (!existing) throw new Error("Contract row vanished mid-extraction");
        const row = existing as unknown as ContractRow;

        const { analysis, derived } = await runCommercialAgreementReview({
            documentId,
            userId,
        });

        const patch: Partial<ContractRow> = {
            extraction_status: "ready",
            extraction_error: null,
            extraction_model: analysis.model || null,
            analysis,
        };

        const fillIfBlank = <K extends keyof ContractDerivedFields & keyof ContractRow>(
            key: K,
        ) => {
            const currentValue = row[key];
            const isBlank =
                currentValue === null ||
                currentValue === undefined ||
                (typeof currentValue === "string" && currentValue.trim() === "");
            if (!isBlank) return;
            const derivedValue = derived[key];
            if (
                derivedValue === null ||
                derivedValue === undefined ||
                (Array.isArray(derivedValue) && derivedValue.length === 0)
            ) {
                return;
            }
            (patch as Record<string, unknown>)[key] = derivedValue;
        };
        fillIfBlank("counterparty");
        fillIfBlank("contract_type");
        fillIfBlank("effective_date");
        fillIfBlank("value_amount");
        fillIfBlank("value_currency");
        fillIfBlank("summary");

        // Title: fall back to a sensible default if the user hasn't customized it.
        const provisional = filename.replace(/\.[^.]+$/, "");
        if (
            (row.title === provisional || !row.title.trim()) &&
            derived.counterparty
        ) {
            patch.title = `${derived.counterparty} – Commercial Agreement`;
        }

        // Tags: union of existing user tags + auto-derived, capped at 10.
        if (derived.tags.length > 0) {
            const merged = Array.from(
                new Set([...(row.tags ?? []), ...derived.tags]),
            ).slice(0, 10);
            patch.tags = merged;
        }

        await db.from("contracts").update(patch).eq("id", contractId);
    } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        console.error(
            `[contracts] extraction failed for ${contractId}:`,
            message,
        );
        await db
            .from("contracts")
            .update({
                extraction_status: "error",
                extraction_error: message.slice(0, 500),
            })
            .eq("id", contractId);
    }
}

async function getOwnedContract(
    contractId: string,
    userId: string,
    db: ReturnType<typeof createServerSupabase>,
) {
    const { data, error } = await db
        .from("contracts")
        .select("*")
        .eq("id", contractId)
        .eq("user_id", userId)
        .single();
    if (error || !data) return null;
    return data as unknown as ContractRow;
}

// ---------------------------------------------------------------------------
// Routes
// ---------------------------------------------------------------------------

// GET /contracts
contractsRouter.get("/", requireAuth, async (_req, res) => {
    const userId = res.locals.userId as string;
    const db = createServerSupabase();
    const { data, error } = await db
        .from("contracts")
        .select("*")
        .eq("user_id", userId)
        .order("created_at", { ascending: false });
    if (error) return void res.status(500).json({ detail: error.message });
    res.json((data ?? []).map((row) => shapeContract(row as ContractRow)));
});

// POST /contracts — multipart file upload + create contract row + extract
contractsRouter.post(
    "/",
    requireAuth,
    singleFileUpload("file"),
    async (req: Request, res: Response) => {
        const userId = res.locals.userId as string;
        const db = createServerSupabase();
        const file = req.file;
        if (!file)
            return void res.status(400).json({ detail: "file is required" });

        const filename = file.originalname;
        const suffix = filename.includes(".")
            ? filename.split(".").pop()!.toLowerCase()
            : "";
        if (!ALLOWED_TYPES.has(suffix)) {
            return void res.status(400).json({
                detail: `Unsupported file type: ${suffix}. Allowed: pdf, docx, doc`,
            });
        }

        const content = file.buffer;
        const buf = content.buffer.slice(
            content.byteOffset,
            content.byteOffset + content.byteLength,
        ) as ArrayBuffer;

        // 1. Create the underlying document row (project_id null => standalone).
        const { data: docRow, error: docErr } = await db
            .from("documents")
            .insert({
                project_id: null,
                user_id: userId,
                filename,
                file_type: suffix,
                size_bytes: content.byteLength,
                status: "processing",
            })
            .select("id")
            .single();
        if (docErr || !docRow) {
            return void res
                .status(500)
                .json({ detail: "Failed to create document record" });
        }
        const documentId = docRow.id as string;

        try {
            const key = storageKey(userId, documentId, filename);
            const contentType =
                suffix === "pdf"
                    ? "application/pdf"
                    : "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
            await uploadFile(key, buf, contentType);

            let pdfStoragePath: string | null = null;
            if (suffix === "docx" || suffix === "doc") {
                try {
                    const pdfBuf = await docxToPdf(content);
                    const pdfKey = convertedPdfKey(userId, documentId);
                    await uploadFile(
                        pdfKey,
                        pdfBuf.buffer.slice(
                            pdfBuf.byteOffset,
                            pdfBuf.byteOffset + pdfBuf.byteLength,
                        ) as ArrayBuffer,
                        "application/pdf",
                    );
                    pdfStoragePath = pdfKey;
                } catch (err) {
                    console.error(
                        `[contracts] DOCX->PDF conversion failed for ${filename}:`,
                        err,
                    );
                }
            } else if (suffix === "pdf") {
                pdfStoragePath = key;
            }

            const { data: versionRow, error: verErr } = await db
                .from("document_versions")
                .insert({
                    document_id: documentId,
                    storage_path: key,
                    pdf_storage_path: pdfStoragePath,
                    source: "upload",
                    version_number: 1,
                    display_name: filename,
                })
                .select("id")
                .single();
            if (verErr || !versionRow) {
                throw new Error(
                    `Failed to record upload version: ${verErr?.message ?? "unknown"}`,
                );
            }

            await db
                .from("documents")
                .update({
                    current_version_id: versionRow.id,
                    size_bytes: content.byteLength,
                    status: "ready",
                    updated_at: new Date().toISOString(),
                })
                .eq("id", documentId);

            // 2. Create the contract row in "pending" state with a placeholder title.
            const provisionalTitle = filename.replace(/\.[^.]+$/, "");
            const { data: contractRow, error: contractErr } = await db
                .from("contracts")
                .insert({
                    user_id: userId,
                    document_id: documentId,
                    title: provisionalTitle,
                    status: "active",
                    extraction_status: "pending",
                    tags: [],
                })
                .select("*")
                .single();
            if (contractErr || !contractRow) {
                throw new Error(
                    `Failed to create contract row: ${contractErr?.message ?? "unknown"}`,
                );
            }

            // 3. Kick off extraction asynchronously — the client will poll.
            const row = contractRow as unknown as ContractRow;
            void runExtraction({
                contractId: row.id,
                userId,
                documentId,
                filename,
            });

            return void res.status(201).json(shapeContract(row));
        } catch (e) {
            await db
                .from("documents")
                .update({ status: "error" })
                .eq("id", documentId);
            await db.from("documents").delete().eq("id", documentId);
            return void res
                .status(500)
                .json({ detail: `Contract upload failed: ${String(e)}` });
        }
    },
);

// GET /contracts/:contractId
contractsRouter.get("/:contractId", requireAuth, async (req, res) => {
    const userId = res.locals.userId as string;
    const db = createServerSupabase();
    const row = await getOwnedContract(req.params.contractId, userId, db);
    if (!row) return void res.status(404).json({ detail: "Contract not found" });
    res.json(shapeContract(row));
});

// PATCH /contracts/:contractId
contractsRouter.patch("/:contractId", requireAuth, async (req, res) => {
    const userId = res.locals.userId as string;
    const db = createServerSupabase();
    const existing = await getOwnedContract(req.params.contractId, userId, db);
    if (!existing)
        return void res.status(404).json({ detail: "Contract not found" });

    const { update, invalid } = pickEditableFields(req.body);
    if (invalid) return void res.status(400).json({ detail: invalid });
    if (Object.keys(update).length === 0) {
        return void res.json(shapeContract(existing));
    }

    const { data, error } = await db
        .from("contracts")
        .update(update)
        .eq("id", existing.id)
        .select("*")
        .single();
    if (error || !data) {
        return void res.status(500).json({ detail: error?.message ?? "update failed" });
    }
    res.json(shapeContract(data as unknown as ContractRow));
});

// DELETE /contracts/:contractId — also removes the underlying document + R2 files
contractsRouter.delete("/:contractId", requireAuth, async (req, res) => {
    const userId = res.locals.userId as string;
    const db = createServerSupabase();
    const existing = await getOwnedContract(req.params.contractId, userId, db);
    if (!existing)
        return void res.status(404).json({ detail: "Contract not found" });

    const { data: versions } = await db
        .from("document_versions")
        .select("storage_path, pdf_storage_path")
        .eq("document_id", existing.document_id);
    await Promise.all(
        (versions ?? []).flatMap((v) =>
            [v.storage_path, v.pdf_storage_path]
                .filter((p): p is string => typeof p === "string" && p.length > 0)
                .map((p) => deleteFile(p).catch(() => {})),
        ),
    );
    // Deleting the document cascades to contracts via FK ON DELETE CASCADE.
    await db.from("documents").delete().eq("id", existing.document_id);
    res.status(204).send();
});

// POST /contracts/:contractId/reextract — re-run LLM extraction on demand
contractsRouter.post("/:contractId/reextract", requireAuth, async (req, res) => {
    const userId = res.locals.userId as string;
    const db = createServerSupabase();
    const existing = await getOwnedContract(req.params.contractId, userId, db);
    if (!existing)
        return void res.status(404).json({ detail: "Contract not found" });

    const { data: doc } = await db
        .from("documents")
        .select("filename")
        .eq("id", existing.document_id)
        .single();
    if (!doc) {
        return void res.status(404).json({ detail: "Document not available" });
    }

    await db
        .from("contracts")
        .update({ extraction_status: "processing", extraction_error: null })
        .eq("id", existing.id);

    void runExtraction({
        contractId: existing.id,
        userId,
        documentId: existing.document_id,
        filename: doc.filename as string,
    });

    res.status(202).json({ ok: true });
});
