"use client";

import { useState } from "react";
import {
    AlertTriangle,
    CheckCircle2,
    Circle,
    ChevronDown,
    ChevronRight,
    Info,
} from "lucide-react";
import type {
    ContractAnalysis,
    ContractAnalysisColumn,
    ContractCellFlag,
} from "@/app/components/shared/types";

interface ContractAnalysisViewProps {
    analysis: ContractAnalysis;
}

const FLAG_STYLES: Record<
    ContractCellFlag,
    { dot: string; label: string; tone: string }
> = {
    green: {
        dot: "bg-emerald-500",
        label: "Standard",
        tone: "text-emerald-700",
    },
    yellow: {
        dot: "bg-amber-500",
        label: "Review",
        tone: "text-amber-700",
    },
    red: {
        dot: "bg-red-500",
        label: "Concern",
        tone: "text-red-700",
    },
    grey: {
        dot: "bg-gray-300",
        label: "Not found",
        tone: "text-gray-500",
    },
};

const FLAG_ICONS: Record<ContractCellFlag, typeof CheckCircle2> = {
    green: CheckCircle2,
    yellow: AlertTriangle,
    red: AlertTriangle,
    grey: Circle,
};

/**
 * Citation marker shape: `[[page:12||quote:"some excerpt"]]` or
 * `[[Yes]]` / `[[USD]]`. We render page citations as a hoverable pill
 * and unwrap the simpler bracketed values to plain text.
 */
function renderRichText(text: string): React.ReactNode[] {
    const out: React.ReactNode[] = [];
    const re = /\[\[(.+?)\]\]/g;
    let lastIndex = 0;
    let match: RegExpExecArray | null;
    let key = 0;

    while ((match = re.exec(text)) !== null) {
        if (match.index > lastIndex) {
            out.push(text.slice(lastIndex, match.index));
        }
        const inner = match[1];
        const pageMatch = inner.match(/^page:(\d+)\|\|(?:quote:)?(.+)$/i);
        if (pageMatch) {
            const page = pageMatch[1];
            const quote = pageMatch[2].trim();
            out.push(
                <span
                    key={`c-${key++}`}
                    title={quote}
                    className="ml-0.5 inline-flex items-center gap-0.5 rounded bg-gray-100 px-1 py-0.5 align-middle text-[10px] font-medium text-gray-600"
                >
                    p.{page}
                </span>,
            );
        } else {
            out.push(
                <span
                    key={`c-${key++}`}
                    className="font-medium text-gray-800"
                >
                    {inner}
                </span>,
            );
        }
        lastIndex = match.index + match[0].length;
    }
    if (lastIndex < text.length) {
        out.push(text.slice(lastIndex));
    }
    return out;
}

function CellSummary({ column }: { column: ContractAnalysisColumn }) {
    // Bulleted lists come back as markdown — render line-by-line.
    if (column.format === "bulleted_list") {
        const items = column.summary
            .split(/\n+/)
            .map((line) => line.replace(/^\s*[*\-•]\s+/, "").trim())
            .filter((line) => line.length > 0);
        if (items.length === 0) {
            return (
                <p className="text-sm text-gray-500 italic">Not addressed</p>
            );
        }
        return (
            <ul className="list-disc pl-5 space-y-1 text-sm text-gray-800">
                {items.map((item, i) => (
                    <li key={i}>{renderRichText(item)}</li>
                ))}
            </ul>
        );
    }

    if (!column.summary.trim()) {
        return <p className="text-sm text-gray-500 italic">Not addressed</p>;
    }

    return (
        <p className="text-sm leading-relaxed text-gray-800 whitespace-pre-wrap">
            {renderRichText(column.summary)}
        </p>
    );
}

function CellCard({ column }: { column: ContractAnalysisColumn }) {
    const [open, setOpen] = useState(false);
    const flagInfo = FLAG_STYLES[column.flag];
    const FlagIcon = FLAG_ICONS[column.flag];
    const hasReasoning = column.reasoning && column.reasoning.trim().length > 0;

    return (
        <div className="rounded-lg border border-gray-100 bg-white p-4">
            <div className="mb-2 flex items-center justify-between gap-3">
                <div className="flex items-center gap-2 min-w-0">
                    <FlagIcon
                        className={`h-3.5 w-3.5 shrink-0 ${flagInfo.tone}`}
                    />
                    <h3 className="truncate text-sm font-medium text-gray-900">
                        {column.name}
                    </h3>
                </div>
                <span
                    className={`inline-flex shrink-0 items-center gap-1 rounded-full bg-gray-50 px-2 py-0.5 text-[10px] font-medium ${flagInfo.tone}`}
                >
                    <span className={`h-1.5 w-1.5 rounded-full ${flagInfo.dot}`} />
                    {flagInfo.label}
                </span>
            </div>

            <CellSummary column={column} />

            {hasReasoning && (
                <div className="mt-2">
                    <button
                        type="button"
                        onClick={() => setOpen((v) => !v)}
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-gray-500 hover:text-gray-800 transition"
                    >
                        {open ? (
                            <ChevronDown className="h-3 w-3" />
                        ) : (
                            <ChevronRight className="h-3 w-3" />
                        )}
                        Reasoning
                    </button>
                    {open && (
                        <p className="mt-1 rounded-md bg-gray-50 p-2 text-xs leading-relaxed text-gray-700 whitespace-pre-wrap">
                            {renderRichText(column.reasoning)}
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}

export function ContractAnalysisView({ analysis }: ContractAnalysisViewProps) {
    const sorted = [...analysis.columns].sort((a, b) => a.index - b.index);
    const concerns = sorted.filter(
        (c) => c.flag === "red" || c.flag === "yellow",
    ).length;

    return (
        <section className="space-y-4">
            <header className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 pb-2">
                <div>
                    <h2 className="text-sm font-medium text-gray-900">
                        {analysis.workflow_title}
                    </h2>
                    <p className="mt-0.5 text-xs text-gray-500">
                        {sorted.length} columns ·{" "}
                        {concerns > 0
                            ? `${concerns} flagged for review`
                            : "no issues flagged"}{" "}
                        · {analysis.model}
                    </p>
                </div>
                <div
                    className="inline-flex items-center gap-1 text-[11px] text-gray-500"
                    title="Hover any p.N pill to see the source quote"
                >
                    <Info className="h-3 w-3" />
                    Hover citations for source text
                </div>
            </header>

            <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
                {sorted.map((col) => (
                    <CellCard key={col.index} column={col} />
                ))}
            </div>
        </section>
    );
}
