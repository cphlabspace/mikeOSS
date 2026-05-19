"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Plus, Search, ChevronDown, Check, RefreshCw } from "lucide-react";
import { listContracts } from "@/app/lib/mikeApi";
import type { Contract, ContractStatus } from "@/app/components/shared/types";
import { ContractsTable } from "@/app/components/contracts/ContractsTable";
import { UploadContractDialog } from "@/app/components/contracts/UploadContractDialog";
import {
    CONTRACT_STATUSES,
    CONTRACT_STATUS_LABELS,
} from "@/app/components/contracts/ContractStatusPill";

const POLL_INTERVAL_MS = 4000;

export default function ContractsPage() {
    const [contracts, setContracts] = useState<Contract[] | null>(null);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [search, setSearch] = useState("");
    const [statusFilter, setStatusFilter] = useState<ContractStatus | null>(
        null,
    );
    const [typeFilter, setTypeFilter] = useState<string | null>(null);
    const [statusOpen, setStatusOpen] = useState(false);
    const [typeOpen, setTypeOpen] = useState(false);
    const [uploadOpen, setUploadOpen] = useState(false);
    const statusRef = useRef<HTMLDivElement>(null);
    const typeRef = useRef<HTMLDivElement>(null);

    // Lightweight poll while any contract is still being extracted, so the
    // table fills in counterparty/type/dates as the LLM finishes.
    const hasPending = useMemo(
        () =>
            (contracts ?? []).some(
                (c) =>
                    c.extraction_status === "pending" ||
                    c.extraction_status === "processing",
            ),
        [contracts],
    );

    useEffect(() => {
        let cancelled = false;

        function load() {
            listContracts()
                .then((data) => {
                    if (cancelled) return;
                    setContracts(data);
                    setLoadError(null);
                })
                .catch((err: unknown) => {
                    if (cancelled) return;
                    setLoadError(
                        err instanceof Error ? err.message : String(err),
                    );
                });
        }

        load();

        if (!hasPending) {
            return () => {
                cancelled = true;
            };
        }
        const handle = setInterval(load, POLL_INTERVAL_MS);
        return () => {
            cancelled = true;
            clearInterval(handle);
        };
    }, [hasPending]);

    const reload = useCallback(() => {
        listContracts()
            .then((data) => {
                setContracts(data);
                setLoadError(null);
            })
            .catch((err: unknown) => {
                setLoadError(err instanceof Error ? err.message : String(err));
            });
    }, []);

    useEffect(() => {
        function close(e: MouseEvent) {
            if (
                statusRef.current &&
                !statusRef.current.contains(e.target as Node)
            ) {
                setStatusOpen(false);
            }
            if (typeRef.current && !typeRef.current.contains(e.target as Node)) {
                setTypeOpen(false);
            }
        }
        document.addEventListener("mousedown", close);
        return () => document.removeEventListener("mousedown", close);
    }, []);

    const types = useMemo(() => {
        const set = new Set<string>();
        (contracts ?? []).forEach((c) => {
            if (c.contract_type) set.add(c.contract_type);
        });
        return Array.from(set).sort();
    }, [contracts]);

    const filtered = useMemo(() => {
        const q = search.trim().toLowerCase();
        return (contracts ?? []).filter((c) => {
            if (statusFilter && c.status !== statusFilter) return false;
            if (typeFilter && c.contract_type !== typeFilter) return false;
            if (!q) return true;
            return (
                c.title.toLowerCase().includes(q) ||
                (c.counterparty ?? "").toLowerCase().includes(q) ||
                (c.contract_type ?? "").toLowerCase().includes(q) ||
                c.tags.some((t) => t.includes(q))
            );
        });
    }, [contracts, search, statusFilter, typeFilter]);

    return (
        <div className="flex h-full w-full flex-col px-4 sm:px-6 lg:px-10 pt-6 pb-8">
            <header className="mb-5 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div>
                    <h1 className="text-xl font-medium text-gray-900">
                        Contracts
                    </h1>
                    <p className="mt-0.5 text-xs text-gray-500">
                        Upload contracts and Mike will file them — extracting
                        counterparty, type, dates, and value for you.
                    </p>
                </div>
                <div className="flex items-center gap-2">
                    <button
                        onClick={reload}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-200 px-2.5 text-xs font-medium text-gray-700 hover:bg-gray-50 transition"
                        title="Refresh"
                    >
                        <RefreshCw className="h-3.5 w-3.5" />
                        Refresh
                    </button>
                    <button
                        onClick={() => setUploadOpen(true)}
                        className="inline-flex h-8 items-center gap-1.5 rounded-md bg-gray-900 px-3 text-xs font-medium text-white hover:bg-gray-700 transition"
                    >
                        <Plus className="h-3.5 w-3.5" />
                        Upload contract
                    </button>
                </div>
            </header>

            <div className="mb-4 flex flex-wrap items-center gap-2">
                <div className="relative flex-1 min-w-[200px] max-w-md">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" />
                    <input
                        type="search"
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Search title, counterparty, type, tag…"
                        className="h-8 w-full rounded-md border border-gray-200 bg-white pl-8 pr-3 text-xs text-gray-800 placeholder-gray-400 outline-none focus:border-gray-300 focus:ring-1 focus:ring-gray-200"
                    />
                </div>

                <div className="relative" ref={statusRef}>
                    <button
                        type="button"
                        onClick={() => setStatusOpen((v) => !v)}
                        className={`inline-flex h-8 items-center gap-1 rounded-md border border-gray-200 px-2.5 text-xs font-medium transition ${
                            statusFilter
                                ? "bg-gray-50 text-gray-900"
                                : "text-gray-600 hover:bg-gray-50"
                        }`}
                    >
                        {statusFilter
                            ? CONTRACT_STATUS_LABELS[statusFilter]
                            : "All statuses"}
                        <ChevronDown className="h-3 w-3" />
                    </button>
                    {statusOpen && (
                        <div className="absolute right-0 top-full z-20 mt-1 w-44 overflow-hidden rounded-lg border border-gray-100 bg-white shadow-lg">
                            <button
                                onClick={() => {
                                    setStatusFilter(null);
                                    setStatusOpen(false);
                                }}
                                className="flex w-full items-center justify-between px-3 py-2 text-xs text-gray-600 hover:bg-gray-50"
                            >
                                All statuses
                                {!statusFilter && (
                                    <Check className="h-3.5 w-3.5 text-gray-400" />
                                )}
                            </button>
                            <div className="border-t border-gray-100" />
                            {CONTRACT_STATUSES.map((s) => (
                                <button
                                    key={s}
                                    onClick={() => {
                                        setStatusFilter(s);
                                        setStatusOpen(false);
                                    }}
                                    className="flex w-full items-center justify-between px-3 py-2 text-xs text-gray-600 hover:bg-gray-50"
                                >
                                    {CONTRACT_STATUS_LABELS[s]}
                                    {statusFilter === s && (
                                        <Check className="h-3.5 w-3.5 text-gray-400" />
                                    )}
                                </button>
                            ))}
                        </div>
                    )}
                </div>

                <div className="relative" ref={typeRef}>
                    <button
                        type="button"
                        onClick={() => setTypeOpen((v) => !v)}
                        disabled={types.length === 0}
                        className={`inline-flex h-8 items-center gap-1 rounded-md border border-gray-200 px-2.5 text-xs font-medium transition ${
                            typeFilter
                                ? "bg-gray-50 text-gray-900"
                                : "text-gray-600 hover:bg-gray-50"
                        } disabled:opacity-40 disabled:cursor-not-allowed`}
                    >
                        {typeFilter ?? "All types"}
                        <ChevronDown className="h-3 w-3" />
                    </button>
                    {typeOpen && types.length > 0 && (
                        <div className="absolute right-0 top-full z-20 mt-1 w-56 max-h-72 overflow-y-auto rounded-lg border border-gray-100 bg-white shadow-lg">
                            <button
                                onClick={() => {
                                    setTypeFilter(null);
                                    setTypeOpen(false);
                                }}
                                className="flex w-full items-center justify-between px-3 py-2 text-xs text-gray-600 hover:bg-gray-50"
                            >
                                All types
                                {!typeFilter && (
                                    <Check className="h-3.5 w-3.5 text-gray-400" />
                                )}
                            </button>
                            <div className="border-t border-gray-100" />
                            {types.map((t) => (
                                <button
                                    key={t}
                                    onClick={() => {
                                        setTypeFilter(t);
                                        setTypeOpen(false);
                                    }}
                                    className="flex w-full items-center justify-between px-3 py-2 text-xs text-gray-600 hover:bg-gray-50"
                                >
                                    <span className="truncate pr-2">{t}</span>
                                    {typeFilter === t && (
                                        <Check className="h-3.5 w-3.5 shrink-0 text-gray-400" />
                                    )}
                                </button>
                            ))}
                        </div>
                    )}
                </div>

                <div className="ml-auto text-xs text-gray-500">
                    {contracts === null
                        ? "Loading…"
                        : `${filtered.length} of ${contracts.length}`}
                </div>
            </div>

            {loadError && (
                <div className="mb-4 rounded-md border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-700">
                    Failed to load contracts: {loadError}
                </div>
            )}

            {contracts === null ? (
                <div className="rounded-lg border border-gray-100 px-6 py-10 text-center text-xs text-gray-500">
                    Loading contracts…
                </div>
            ) : (
                <ContractsTable contracts={filtered} />
            )}

            <UploadContractDialog
                open={uploadOpen}
                onClose={() => setUploadOpen(false)}
                onUploaded={(c) => {
                    setContracts((prev) => (prev ? [c, ...prev] : [c]));
                }}
            />
        </div>
    );
}
