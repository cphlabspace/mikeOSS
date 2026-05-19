"use client";

import { useCallback, useRef, useState } from "react";
import { Upload, X, FileText, Loader2, AlertCircle } from "lucide-react";
import { getApiBase, uploadContract } from "@/app/lib/mikeApi";
import type { Contract } from "@/app/components/shared/types";

interface UploadContractDialogProps {
    open: boolean;
    onClose: () => void;
    onUploaded: (contract: Contract) => void;
}

interface UploadingFile {
    name: string;
    state: "pending" | "uploading" | "done" | "error";
    error?: string;
}

const ACCEPTED = ".pdf,.docx,.doc";
const ACCEPTED_EXT = new Set(["pdf", "docx", "doc"]);

export function UploadContractDialog({
    open,
    onClose,
    onUploaded,
}: UploadContractDialogProps) {
    const [queue, setQueue] = useState<UploadingFile[]>([]);
    const [isDragging, setIsDragging] = useState(false);
    const [busy, setBusy] = useState(false);
    const inputRef = useRef<HTMLInputElement>(null);

    const reset = useCallback(() => {
        setQueue([]);
        setBusy(false);
    }, []);

    const handleClose = useCallback(() => {
        if (busy) return;
        reset();
        onClose();
    }, [busy, onClose, reset]);

    const uploadAll = useCallback(
        async (files: File[]) => {
            const accepted = files.filter((f) => {
                const ext = f.name.split(".").pop()?.toLowerCase() ?? "";
                return ACCEPTED_EXT.has(ext);
            });
            if (accepted.length === 0) return;

            setBusy(true);
            setQueue(
                accepted.map((f) => ({
                    name: f.name,
                    state: "pending" as const,
                })),
            );

            for (let i = 0; i < accepted.length; i++) {
                setQueue((prev) =>
                    prev.map((item, idx) =>
                        idx === i ? { ...item, state: "uploading" } : item,
                    ),
                );
                try {
                    const contract = await uploadContract(accepted[i]);
                    setQueue((prev) =>
                        prev.map((item, idx) =>
                            idx === i ? { ...item, state: "done" } : item,
                        ),
                    );
                    onUploaded(contract);
                } catch (err) {
                    setQueue((prev) =>
                        prev.map((item, idx) =>
                            idx === i
                                ? {
                                      ...item,
                                      state: "error",
                                      error:
                                          err instanceof Error
                                              ? err.message
                                              : String(err),
                                  }
                                : item,
                        ),
                    );
                }
            }

            setBusy(false);
        },
        [onUploaded],
    );

    const handleFiles = useCallback(
        (filelist: FileList | null) => {
            if (!filelist || filelist.length === 0) return;
            void uploadAll(Array.from(filelist));
        },
        [uploadAll],
    );

    if (!open) return null;

    const allDone =
        queue.length > 0 && queue.every((item) => item.state !== "uploading");
    const anyFailed = queue.some((item) => item.state === "error");
    const apiBase = getApiBase();

    return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 px-4">
            <div className="w-full max-w-lg rounded-xl bg-white shadow-xl">
                <div className="flex items-start justify-between px-5 py-4 border-b border-gray-100">
                    <div>
                        <h2 className="text-base font-medium text-gray-900">
                            Upload contracts
                        </h2>
                        <p className="mt-0.5 text-xs text-gray-500">
                            PDF, DOCX, or DOC. Metadata is extracted
                            automatically after upload.
                        </p>
                    </div>
                    <button
                        onClick={handleClose}
                        disabled={busy}
                        className="rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700 transition disabled:opacity-40"
                        aria-label="Close"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>

                <div className="px-5 py-5">
                    {queue.length === 0 ? (
                        <button
                            type="button"
                            onClick={() => inputRef.current?.click()}
                            onDragOver={(e) => {
                                e.preventDefault();
                                setIsDragging(true);
                            }}
                            onDragLeave={() => setIsDragging(false)}
                            onDrop={(e) => {
                                e.preventDefault();
                                setIsDragging(false);
                                handleFiles(e.dataTransfer.files);
                            }}
                            className={`flex w-full flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-6 py-10 text-center transition ${
                                isDragging
                                    ? "border-gray-400 bg-gray-50"
                                    : "border-gray-200 hover:border-gray-300 hover:bg-gray-50"
                            }`}
                        >
                            <Upload className="h-6 w-6 text-gray-400" />
                            <div className="text-sm font-medium text-gray-700">
                                Click to upload or drag and drop
                            </div>
                            <div className="text-xs text-gray-500">
                                PDF, DOCX, DOC — up to 100 MB each
                            </div>
                        </button>
                    ) : (
                        <div className="space-y-2">
                            {queue.map((item, idx) => (
                                <div
                                    key={idx}
                                    className="flex items-center gap-3 rounded-md border border-gray-100 bg-gray-50/50 px-3 py-2"
                                >
                                    <FileText className="h-4 w-4 flex-shrink-0 text-gray-400" />
                                    <div className="min-w-0 flex-1">
                                        <div className="truncate text-sm text-gray-800">
                                            {item.name}
                                        </div>
                                        {item.state === "error" && (
                                            <div className="mt-0.5 truncate text-xs text-red-600">
                                                {item.error}
                                            </div>
                                        )}
                                    </div>
                                    {item.state === "uploading" && (
                                        <Loader2 className="h-4 w-4 animate-spin text-gray-500" />
                                    )}
                                    {item.state === "done" && (
                                        <span className="text-xs font-medium text-emerald-600">
                                            Uploaded
                                        </span>
                                    )}
                                    {item.state === "error" && (
                                        <AlertCircle className="h-4 w-4 text-red-500" />
                                    )}
                                </div>
                            ))}
                        </div>
                    )}

                    <input
                        ref={inputRef}
                        type="file"
                        accept={ACCEPTED}
                        multiple
                        className="hidden"
                        onChange={(e) => handleFiles(e.target.files)}
                    />

                    {anyFailed && (
                        <div className="mt-3 rounded-md border border-amber-100 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                            <div className="font-medium">
                                Upload failed — likely causes
                            </div>
                            <ul className="mt-1 list-disc pl-4 space-y-0.5">
                                <li>
                                    Backend URL the page is using:{" "}
                                    <code className="rounded bg-white/60 px-1 py-0.5">
                                        {apiBase}
                                    </code>
                                    . If that&apos;s wrong, rebuild the
                                    frontend with the correct{" "}
                                    <code>NEXT_PUBLIC_API_BASE_URL</code>.
                                </li>
                                <li>
                                    Backend&apos;s <code>FRONTEND_URL</code>{" "}
                                    must exactly equal this page&apos;s origin
                                    so CORS allows the upload.
                                </li>
                                <li>
                                    On free-tier hosts the backend may be
                                    sleeping — wait a few seconds and try
                                    again.
                                </li>
                                <li>
                                    Browser DevTools → Network tab will show
                                    the precise failure mode for this request.
                                </li>
                            </ul>
                        </div>
                    )}
                </div>

                <div className="flex items-center justify-end gap-2 px-5 py-3 border-t border-gray-100">
                    {allDone ? (
                        <button
                            onClick={handleClose}
                            className="rounded-md bg-gray-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-gray-700 transition"
                        >
                            Done
                        </button>
                    ) : (
                        <button
                            onClick={handleClose}
                            disabled={busy}
                            className="rounded-md px-4 py-1.5 text-sm font-medium text-gray-600 hover:bg-gray-100 transition disabled:opacity-40"
                        >
                            Cancel
                        </button>
                    )}
                </div>
            </div>
        </div>
    );
}
