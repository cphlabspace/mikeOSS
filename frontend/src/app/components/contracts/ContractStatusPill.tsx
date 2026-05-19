"use client";

import type { ContractStatus } from "@/app/components/shared/types";

const STYLES: Record<ContractStatus, string> = {
    draft: "bg-gray-100 text-gray-700",
    active: "bg-emerald-50 text-emerald-700",
    expired: "bg-amber-50 text-amber-700",
    terminated: "bg-red-50 text-red-700",
    archived: "bg-gray-100 text-gray-500",
};

const LABELS: Record<ContractStatus, string> = {
    draft: "Draft",
    active: "Active",
    expired: "Expired",
    terminated: "Terminated",
    archived: "Archived",
};

export function ContractStatusPill({ status }: { status: ContractStatus }) {
    return (
        <span
            className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${STYLES[status]}`}
        >
            {LABELS[status]}
        </span>
    );
}

export const CONTRACT_STATUSES: ContractStatus[] = [
    "draft",
    "active",
    "expired",
    "terminated",
    "archived",
];

export const CONTRACT_STATUS_LABELS = LABELS;
