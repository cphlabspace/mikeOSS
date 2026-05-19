"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
    ArrowDown,
    ArrowUp,
    ArrowUpDown,
    Loader2,
    AlertCircle,
} from "lucide-react";
import type { Contract } from "@/app/components/shared/types";
import { ContractStatusPill } from "./ContractStatusPill";

type SortKey =
    | "title"
    | "counterparty"
    | "contract_type"
    | "effective_date"
    | "expiry_date"
    | "value_amount"
    | "status"
    | "created_at";
type SortDir = "asc" | "desc";

interface ContractsTableProps {
    contracts: Contract[];
}

const COLUMNS: { key: SortKey; label: string; align?: "right" }[] = [
    { key: "title", label: "Title" },
    { key: "counterparty", label: "Counterparty" },
    { key: "contract_type", label: "Type" },
    { key: "effective_date", label: "Effective" },
    { key: "expiry_date", label: "Expiry" },
    { key: "value_amount", label: "Value", align: "right" },
    { key: "status", label: "Status" },
    { key: "created_at", label: "Added" },
];

function formatDate(iso: string | null) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleDateString(undefined, {
        day: "numeric",
        month: "short",
        year: "numeric",
    });
}

function formatValue(amount: number | null, currency: string | null) {
    if (amount === null || amount === undefined) return "—";
    try {
        return new Intl.NumberFormat(undefined, {
            style: "currency",
            currency: currency ?? "USD",
            maximumFractionDigits: 0,
        }).format(amount);
    } catch {
        return `${amount.toLocaleString()} ${currency ?? ""}`.trim();
    }
}

function compare(a: Contract, b: Contract, key: SortKey, dir: SortDir): number {
    const mult = dir === "asc" ? 1 : -1;
    const av = a[key];
    const bv = b[key];
    if (av === null || av === undefined) return 1; // nulls last
    if (bv === null || bv === undefined) return -1;
    if (typeof av === "number" && typeof bv === "number") {
        return (av - bv) * mult;
    }
    return String(av).localeCompare(String(bv)) * mult;
}

export function ContractsTable({ contracts }: ContractsTableProps) {
    const [sortKey, setSortKey] = useState<SortKey>("created_at");
    const [sortDir, setSortDir] = useState<SortDir>("desc");

    const sorted = useMemo(() => {
        return [...contracts].sort((a, b) => compare(a, b, sortKey, sortDir));
    }, [contracts, sortKey, sortDir]);

    function onHeaderClick(key: SortKey) {
        if (sortKey === key) {
            setSortDir((d) => (d === "asc" ? "desc" : "asc"));
        } else {
            setSortKey(key);
            setSortDir(key === "title" || key === "counterparty" ? "asc" : "desc");
        }
    }

    if (contracts.length === 0) {
        return (
            <div className="rounded-lg border border-dashed border-gray-200 px-6 py-16 text-center">
                <div className="text-sm font-medium text-gray-700">
                    No contracts yet
                </div>
                <div className="mt-1 text-xs text-gray-500">
                    Upload your first contract to start filing them
                    automatically.
                </div>
            </div>
        );
    }

    return (
        <div className="overflow-x-auto rounded-lg border border-gray-100">
            <table className="min-w-full divide-y divide-gray-100">
                <thead className="bg-gray-50/60">
                    <tr>
                        {COLUMNS.map((col) => {
                            const active = sortKey === col.key;
                            const Icon = active
                                ? sortDir === "asc"
                                    ? ArrowUp
                                    : ArrowDown
                                : ArrowUpDown;
                            return (
                                <th
                                    key={col.key}
                                    scope="col"
                                    className={`whitespace-nowrap px-3 py-2 text-xs font-medium text-gray-500 ${
                                        col.align === "right"
                                            ? "text-right"
                                            : "text-left"
                                    }`}
                                >
                                    <button
                                        type="button"
                                        onClick={() => onHeaderClick(col.key)}
                                        className={`inline-flex items-center gap-1 hover:text-gray-800 transition ${
                                            active ? "text-gray-800" : ""
                                        } ${
                                            col.align === "right"
                                                ? "ml-auto"
                                                : ""
                                        }`}
                                    >
                                        {col.label}
                                        <Icon className="h-3 w-3 opacity-60" />
                                    </button>
                                </th>
                            );
                        })}
                    </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 bg-white">
                    {sorted.map((c) => {
                        const extracting =
                            c.extraction_status === "pending" ||
                            c.extraction_status === "processing";
                        const errored = c.extraction_status === "error";
                        return (
                            <tr
                                key={c.id}
                                className="hover:bg-gray-50/60 transition"
                            >
                                <td className="whitespace-nowrap px-3 py-2 text-sm text-gray-900">
                                    <Link
                                        href={`/contracts/${c.id}`}
                                        className="font-medium text-gray-900 hover:underline"
                                    >
                                        {c.title}
                                    </Link>
                                    {extracting && (
                                        <Loader2
                                            className="ml-1.5 inline h-3 w-3 animate-spin text-gray-400"
                                            aria-label="Extracting metadata"
                                        />
                                    )}
                                    {errored && (
                                        <AlertCircle
                                            className="ml-1.5 inline h-3 w-3 text-amber-500"
                                            aria-label="Extraction error"
                                        />
                                    )}
                                </td>
                                <td className="px-3 py-2 text-sm text-gray-700">
                                    {c.counterparty ?? "—"}
                                </td>
                                <td className="px-3 py-2 text-sm text-gray-700">
                                    {c.contract_type ?? "—"}
                                </td>
                                <td className="whitespace-nowrap px-3 py-2 text-sm text-gray-700">
                                    {formatDate(c.effective_date)}
                                </td>
                                <td className="whitespace-nowrap px-3 py-2 text-sm text-gray-700">
                                    {formatDate(c.expiry_date)}
                                </td>
                                <td className="whitespace-nowrap px-3 py-2 text-right text-sm text-gray-700">
                                    {formatValue(c.value_amount, c.value_currency)}
                                </td>
                                <td className="px-3 py-2 text-sm">
                                    <ContractStatusPill status={c.status} />
                                </td>
                                <td className="whitespace-nowrap px-3 py-2 text-sm text-gray-500">
                                    {formatDate(c.created_at)}
                                </td>
                            </tr>
                        );
                    })}
                </tbody>
            </table>
        </div>
    );
}
