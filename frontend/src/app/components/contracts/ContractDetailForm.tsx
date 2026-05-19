"use client";

import { useEffect, useState } from "react";
import { Loader2, Save, AlertCircle, RotateCcw } from "lucide-react";
import type {
    Contract,
    ContractStatus,
    ContractUpdatePayload,
} from "@/app/components/shared/types";
import {
    CONTRACT_STATUSES,
    CONTRACT_STATUS_LABELS,
} from "./ContractStatusPill";

interface ContractDetailFormProps {
    contract: Contract;
    onSave: (payload: ContractUpdatePayload) => Promise<void>;
    onReextract: () => Promise<void>;
}

interface FormState {
    title: string;
    counterparty: string;
    contract_type: string;
    effective_date: string;
    expiry_date: string;
    value_amount: string;
    value_currency: string;
    status: ContractStatus;
    summary: string;
    tagsText: string;
}

function toState(c: Contract): FormState {
    return {
        title: c.title,
        counterparty: c.counterparty ?? "",
        contract_type: c.contract_type ?? "",
        effective_date: c.effective_date ?? "",
        expiry_date: c.expiry_date ?? "",
        value_amount:
            c.value_amount === null || c.value_amount === undefined
                ? ""
                : String(c.value_amount),
        value_currency: c.value_currency ?? "",
        status: c.status,
        summary: c.summary ?? "",
        tagsText: c.tags.join(", "),
    };
}

function diffPayload(
    state: FormState,
    original: Contract,
): ContractUpdatePayload {
    const payload: ContractUpdatePayload = {};
    const nullable = (v: string) => (v.trim() === "" ? null : v.trim());

    if (state.title.trim() !== original.title) {
        payload.title = state.title.trim();
    }
    if (nullable(state.counterparty) !== original.counterparty) {
        payload.counterparty = nullable(state.counterparty);
    }
    if (nullable(state.contract_type) !== original.contract_type) {
        payload.contract_type = nullable(state.contract_type);
    }
    if (nullable(state.effective_date) !== original.effective_date) {
        payload.effective_date = nullable(state.effective_date);
    }
    if (nullable(state.expiry_date) !== original.expiry_date) {
        payload.expiry_date = nullable(state.expiry_date);
    }
    const valueNum =
        state.value_amount.trim() === ""
            ? null
            : Number.parseFloat(state.value_amount);
    if (valueNum !== original.value_amount) {
        payload.value_amount = valueNum;
    }
    if (nullable(state.value_currency) !== original.value_currency) {
        payload.value_currency = nullable(state.value_currency);
    }
    if (state.status !== original.status) payload.status = state.status;
    if (nullable(state.summary) !== original.summary) {
        payload.summary = nullable(state.summary);
    }
    const tags = state.tagsText
        .split(",")
        .map((t) => t.trim().toLowerCase())
        .filter((t) => t.length > 0);
    const tagsEqual =
        tags.length === original.tags.length &&
        tags.every((t, i) => t === original.tags[i]);
    if (!tagsEqual) payload.tags = tags;
    return payload;
}

export function ContractDetailForm({
    contract,
    onSave,
    onReextract,
}: ContractDetailFormProps) {
    const [state, setState] = useState<FormState>(toState(contract));
    const [saving, setSaving] = useState(false);
    const [reextracting, setReextracting] = useState(false);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        setState(toState(contract));
    }, [contract]);

    const payload = diffPayload(state, contract);
    const dirty = Object.keys(payload).length > 0;

    async function handleSave() {
        if (!dirty || saving) return;
        setSaving(true);
        setError(null);
        try {
            await onSave(payload);
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setSaving(false);
        }
    }

    async function handleReextract() {
        if (reextracting) return;
        setReextracting(true);
        setError(null);
        try {
            await onReextract();
        } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
        } finally {
            setReextracting(false);
        }
    }

    const isExtracting =
        contract.extraction_status === "pending" ||
        contract.extraction_status === "processing";

    return (
        <form
            onSubmit={(e) => {
                e.preventDefault();
                void handleSave();
            }}
            className="space-y-5"
        >
            {isExtracting && (
                <div className="flex items-center gap-2 rounded-md border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-700">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Extracting contract details. Fields will auto-populate when
                    the model finishes.
                </div>
            )}
            {contract.extraction_status === "error" && (
                <div className="flex items-center gap-2 rounded-md border border-amber-100 bg-amber-50 px-3 py-2 text-xs text-amber-700">
                    <AlertCircle className="h-3.5 w-3.5" />
                    Extraction failed
                    {contract.extraction_error
                        ? `: ${contract.extraction_error}`
                        : "."}
                    {" "}
                    You can still fill in the fields manually below.
                </div>
            )}

            <Field label="Title" required>
                <input
                    type="text"
                    value={state.title}
                    onChange={(e) =>
                        setState((s) => ({ ...s, title: e.target.value }))
                    }
                    className="form-input"
                />
            </Field>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field label="Counterparty">
                    <input
                        type="text"
                        value={state.counterparty}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                counterparty: e.target.value,
                            }))
                        }
                        className="form-input"
                        placeholder="e.g. Acme Corp."
                    />
                </Field>
                <Field label="Type">
                    <input
                        type="text"
                        value={state.contract_type}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                contract_type: e.target.value,
                            }))
                        }
                        className="form-input"
                        placeholder="e.g. NDA, MSA, SOW"
                    />
                </Field>
                <Field label="Effective date">
                    <input
                        type="date"
                        value={state.effective_date}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                effective_date: e.target.value,
                            }))
                        }
                        className="form-input"
                    />
                </Field>
                <Field label="Expiry date">
                    <input
                        type="date"
                        value={state.expiry_date}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                expiry_date: e.target.value,
                            }))
                        }
                        className="form-input"
                    />
                </Field>
                <Field label="Value">
                    <input
                        type="number"
                        step="0.01"
                        value={state.value_amount}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                value_amount: e.target.value,
                            }))
                        }
                        className="form-input"
                        placeholder="0"
                    />
                </Field>
                <Field label="Currency">
                    <input
                        type="text"
                        value={state.value_currency}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                value_currency: e.target.value
                                    .toUpperCase()
                                    .slice(0, 5),
                            }))
                        }
                        className="form-input"
                        placeholder="USD"
                    />
                </Field>
                <Field label="Status">
                    <select
                        value={state.status}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                status: e.target.value as ContractStatus,
                            }))
                        }
                        className="form-input"
                    >
                        {CONTRACT_STATUSES.map((s) => (
                            <option key={s} value={s}>
                                {CONTRACT_STATUS_LABELS[s]}
                            </option>
                        ))}
                    </select>
                </Field>
                <Field label="Tags">
                    <input
                        type="text"
                        value={state.tagsText}
                        onChange={(e) =>
                            setState((s) => ({
                                ...s,
                                tagsText: e.target.value,
                            }))
                        }
                        className="form-input"
                        placeholder="comma, separated, tags"
                    />
                </Field>
            </div>

            <Field label="Summary">
                <textarea
                    value={state.summary}
                    onChange={(e) =>
                        setState((s) => ({ ...s, summary: e.target.value }))
                    }
                    rows={3}
                    className="form-input resize-none"
                    placeholder="A short description of the contract"
                />
            </Field>

            {error && (
                <div className="rounded-md border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-700">
                    {error}
                </div>
            )}

            <div className="flex flex-wrap items-center gap-2 pt-2">
                <button
                    type="submit"
                    disabled={!dirty || saving}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md bg-gray-900 px-3 text-xs font-medium text-white hover:bg-gray-700 transition disabled:opacity-40 disabled:cursor-not-allowed"
                >
                    {saving ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                        <Save className="h-3.5 w-3.5" />
                    )}
                    Save changes
                </button>
                <button
                    type="button"
                    onClick={() => void handleReextract()}
                    disabled={reextracting || isExtracting}
                    className="inline-flex h-8 items-center gap-1.5 rounded-md border border-gray-200 px-2.5 text-xs font-medium text-gray-700 hover:bg-gray-50 transition disabled:opacity-40"
                >
                    {reextracting ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                        <RotateCcw className="h-3.5 w-3.5" />
                    )}
                    Re-extract from document
                </button>
                {dirty && (
                    <span className="text-xs text-gray-500">Unsaved changes</span>
                )}
            </div>

            <style jsx>{`
                .form-input {
                    width: 100%;
                    height: 2rem;
                    padding: 0 0.625rem;
                    font-size: 0.8125rem;
                    color: rgb(31, 41, 55);
                    background: white;
                    border: 1px solid rgb(229, 231, 235);
                    border-radius: 0.375rem;
                    outline: none;
                    transition: border-color 0.15s, box-shadow 0.15s;
                }
                .form-input:focus {
                    border-color: rgb(209, 213, 219);
                    box-shadow: 0 0 0 1px rgb(229, 231, 235);
                }
                textarea.form-input {
                    height: auto;
                    padding-top: 0.5rem;
                    padding-bottom: 0.5rem;
                }
            `}</style>
        </form>
    );
}

function Field({
    label,
    required,
    children,
}: {
    label: string;
    required?: boolean;
    children: React.ReactNode;
}) {
    return (
        <label className="block">
            <span className="mb-1 block text-xs font-medium text-gray-600">
                {label}
                {required && <span className="ml-0.5 text-red-500">*</span>}
            </span>
            {children}
        </label>
    );
}
