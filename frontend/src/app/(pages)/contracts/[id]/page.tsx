"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { ArrowLeft, Trash2, Download, Loader2 } from "lucide-react";
import {
    deleteContract,
    getContract,
    getDocumentUrl,
    reextractContract,
    updateContract,
} from "@/app/lib/mikeApi";
import type {
    Contract,
    ContractUpdatePayload,
} from "@/app/components/shared/types";
import { ContractAnalysisView } from "@/app/components/contracts/ContractAnalysisView";
import { ContractDetailForm } from "@/app/components/contracts/ContractDetailForm";
import { ContractStatusPill } from "@/app/components/contracts/ContractStatusPill";

const POLL_INTERVAL_MS = 3500;

export default function ContractDetailPage() {
    const params = useParams<{ id: string }>();
    const router = useRouter();
    const contractId = params?.id;
    const [contract, setContract] = useState<Contract | null>(null);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [docUrl, setDocUrl] = useState<string | null>(null);
    const [docUrlError, setDocUrlError] = useState<string | null>(null);
    const [deleting, setDeleting] = useState(false);

    const reload = useCallback(() => {
        if (!contractId) return Promise.resolve();
        return getContract(contractId)
            .then((data) => {
                setContract(data);
                setLoadError(null);
            })
            .catch((err: unknown) => {
                setLoadError(err instanceof Error ? err.message : String(err));
            });
    }, [contractId]);

    useEffect(() => {
        if (!contractId) return;
        let cancelled = false;
        getContract(contractId)
            .then((data) => {
                if (cancelled) return;
                setContract(data);
                setLoadError(null);
            })
            .catch((err: unknown) => {
                if (cancelled) return;
                setLoadError(err instanceof Error ? err.message : String(err));
            });
        return () => {
            cancelled = true;
        };
    }, [contractId]);

    const documentId = contract?.document_id;
    useEffect(() => {
        if (!documentId) return;
        // Fetch a presigned URL for the underlying document once.
        let cancelled = false;
        getDocumentUrl(documentId)
            .then((res) => {
                if (!cancelled) setDocUrl(res.url);
            })
            .catch((err: unknown) => {
                if (!cancelled) {
                    setDocUrlError(
                        err instanceof Error ? err.message : String(err),
                    );
                }
            });
        return () => {
            cancelled = true;
        };
    }, [documentId]);

    const isExtracting =
        contract?.extraction_status === "pending" ||
        contract?.extraction_status === "processing";

    useEffect(() => {
        if (!isExtracting || !contractId) return;
        const handle = setInterval(() => {
            getContract(contractId)
                .then((data) => {
                    setContract(data);
                    setLoadError(null);
                })
                .catch((err: unknown) => {
                    setLoadError(
                        err instanceof Error ? err.message : String(err),
                    );
                });
        }, POLL_INTERVAL_MS);
        return () => clearInterval(handle);
    }, [isExtracting, contractId]);

    const handleSave = useCallback(
        async (payload: ContractUpdatePayload) => {
            if (!contractId) return;
            const updated = await updateContract(contractId, payload);
            setContract(updated);
        },
        [contractId],
    );

    const handleReextract = useCallback(async () => {
        if (!contractId) return;
        await reextractContract(contractId);
        await reload();
    }, [contractId, reload]);

    const handleDelete = useCallback(async () => {
        if (!contractId || !contract) return;
        const ok = window.confirm(
            `Delete "${contract.title}"? This permanently removes the contract and its file.`,
        );
        if (!ok) return;
        setDeleting(true);
        try {
            await deleteContract(contractId);
            router.push("/contracts");
        } catch (err) {
            setLoadError(err instanceof Error ? err.message : String(err));
            setDeleting(false);
        }
    }, [contract, contractId, router]);

    if (loadError) {
        return (
            <div className="p-8">
                <Link
                    href="/contracts"
                    className="inline-flex items-center gap-1 text-xs text-gray-600 hover:text-gray-900"
                >
                    <ArrowLeft className="h-3.5 w-3.5" />
                    Back to contracts
                </Link>
                <div className="mt-4 rounded-md border border-red-100 bg-red-50 px-3 py-2 text-sm text-red-700">
                    {loadError}
                </div>
            </div>
        );
    }

    if (!contract) {
        return (
            <div className="flex h-full items-center justify-center text-xs text-gray-500">
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                Loading contract…
            </div>
        );
    }

    return (
        <div className="flex h-full w-full flex-col">
            <header className="border-b border-gray-100 px-4 sm:px-6 lg:px-10 py-4">
                <div className="flex items-center justify-between gap-4">
                    <div className="min-w-0">
                        <Link
                            href="/contracts"
                            className="inline-flex items-center gap-1 text-xs text-gray-500 hover:text-gray-800 transition"
                        >
                            <ArrowLeft className="h-3.5 w-3.5" />
                            Back to contracts
                        </Link>
                        <div className="mt-1 flex items-center gap-3">
                            <h1 className="truncate text-lg font-medium text-gray-900">
                                {contract.title}
                            </h1>
                            <ContractStatusPill status={contract.status} />
                        </div>
                    </div>
                    <div className="flex items-center gap-2">
                        {docUrl && (
                            <a
                                href={docUrl}
                                download
                                className="inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-200 px-2.5 text-xs font-medium text-gray-700 hover:bg-gray-50 transition"
                            >
                                <Download className="h-3.5 w-3.5" />
                                Download
                            </a>
                        )}
                        <button
                            onClick={() => void handleDelete()}
                            disabled={deleting}
                            className="inline-flex h-8 items-center gap-1.5 rounded-md border border-red-100 px-2.5 text-xs font-medium text-red-600 hover:bg-red-50 transition disabled:opacity-40"
                        >
                            {deleting ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                                <Trash2 className="h-3.5 w-3.5" />
                            )}
                            Delete
                        </button>
                    </div>
                </div>
            </header>

            <div className="flex flex-1 flex-col overflow-y-auto">
                <div className="flex flex-col lg:flex-row lg:items-stretch border-b border-gray-100">
                    <div className="flex-1 px-4 sm:px-6 lg:px-10 py-6">
                        <ContractDetailForm
                            contract={contract}
                            onSave={handleSave}
                            onReextract={handleReextract}
                        />
                    </div>
                    <div className="border-t border-gray-100 lg:w-[44%] lg:border-l lg:border-t-0 bg-gray-50/50">
                        <div className="flex h-full min-h-[420px] flex-col">
                            <div className="border-b border-gray-100 px-4 py-2 text-xs font-medium text-gray-600">
                                Source document
                            </div>
                            {docUrlError ? (
                                <div className="m-4 rounded-md border border-amber-100 bg-amber-50 px-3 py-2 text-xs text-amber-700">
                                    Could not load document preview:{" "}
                                    {docUrlError}
                                </div>
                            ) : docUrl ? (
                                <iframe
                                    src={docUrl}
                                    title="Contract document"
                                    className="h-full min-h-[420px] w-full flex-1 bg-white"
                                />
                            ) : (
                                <div className="flex flex-1 items-center justify-center text-xs text-gray-500">
                                    <Loader2 className="mr-2 h-3.5 w-3.5 animate-spin" />
                                    Loading preview…
                                </div>
                            )}
                        </div>
                    </div>
                </div>

                <div className="px-4 sm:px-6 lg:px-10 py-6">
                    {contract.analysis ? (
                        <ContractAnalysisView analysis={contract.analysis} />
                    ) : isExtracting ? (
                        <div className="flex items-center gap-2 rounded-md border border-blue-100 bg-blue-50 px-3 py-3 text-xs text-blue-700">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Running Commercial Agreement Review against the
                            document. This usually takes 20–60 seconds; the
                            page will update automatically.
                        </div>
                    ) : contract.extraction_status === "error" ? (
                        <div className="rounded-md border border-amber-100 bg-amber-50 px-3 py-3 text-xs text-amber-700">
                            Analysis didn&apos;t finish — try{" "}
                            <strong>Re-extract from document</strong> above. If
                            it keeps failing, check that you have an LLM
                            provider key configured in{" "}
                            <strong>Account → Models &amp; API Keys</strong>.
                        </div>
                    ) : (
                        <div className="rounded-md border border-gray-100 bg-gray-50 px-3 py-3 text-xs text-gray-500">
                            No analysis available yet.
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
