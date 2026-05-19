/**
 * Runtime health check for the document conversion pipeline.
 *
 * Mike relies on LibreOffice (the `soffice` binary) to render DOCX/DOC
 * files to PDF for in-browser display. In production this is the single
 * most fragile dependency: the binary has to be on PATH inside the
 * runtime container, and certain hosting setups (default Node builds on
 * Railway / Render / Fly, slim Docker images) don't include it.
 *
 * `checkConversionHealth` exposes that state to the operator at runtime
 * by:
 *   1. Locating the `soffice` binary on PATH.
 *   2. Asking it for its version string.
 *   3. Performing a tiny end-to-end DOCX → PDF conversion using the same
 *      code path the upload pipeline uses (`docxToPdf`). This catches
 *      problems that `which`/`--version` can't, e.g. missing fonts,
 *      missing libraries, or a sandboxing issue that prevents soffice
 *      from spawning its child profile process.
 *
 * The result is plain JSON suitable for surfacing on a `/health/...`
 * endpoint that operators can hit from a browser or a shell.
 */

import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { docxToPdf } from "./convert";

const execFileAsync = promisify(execFile);

export interface ConversionHealth {
    ok: boolean;
    /** Where `soffice` was found, e.g. `/usr/bin/soffice`. */
    soffice_path: string | null;
    /** First line of `soffice --version`. */
    soffice_version: string | null;
    /** Result of a tiny test DOCX→PDF conversion. */
    test_conversion: {
        ok: boolean;
        ms: number;
        bytes: number | null;
        error: string | null;
    };
    /** Any error from the lookup phase (e.g. `soffice` not on PATH). */
    lookup_error: string | null;
    /** Helpful next step when something's wrong. */
    hint: string | null;
}

/**
 * The smallest valid DOCX I can hand-build without bringing in `docx`.
 * It's literally the OOXML "Hello" document. Generated once at module
 * load to avoid bundling time growth.
 */
async function buildTinyDocx(): Promise<Buffer> {
    const JSZip = (await import("jszip")).default;
    const zip = new JSZip();

    zip.file(
        "[Content_Types].xml",
        `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>`,
    );
    zip.folder("_rels")!.file(
        ".rels",
        `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>`,
    );
    zip.folder("word")!.file(
        "document.xml",
        `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>Mike conversion health check</w:t></w:r></w:p></w:body>
</w:document>`,
    );

    return zip.generateAsync({ type: "nodebuffer" });
}

async function locateSoffice(): Promise<{
    path: string | null;
    version: string | null;
    error: string | null;
}> {
    // Try `which soffice` first, then `which libreoffice` — different
    // distros ship one or the other.
    for (const name of ["soffice", "libreoffice"]) {
        try {
            const { stdout } = await execFileAsync("which", [name], {
                timeout: 5_000,
            });
            const path = stdout.trim();
            if (!path) continue;
            try {
                const { stdout: ver } = await execFileAsync(name, ["--version"], {
                    timeout: 10_000,
                });
                return {
                    path,
                    version: ver.split("\n")[0]?.trim() ?? null,
                    error: null,
                };
            } catch (err) {
                return {
                    path,
                    version: null,
                    error: `Found ${path} but \`${name} --version\` failed: ${
                        err instanceof Error ? err.message : String(err)
                    }`,
                };
            }
        } catch {
            // not found, try next
        }
    }
    return {
        path: null,
        version: null,
        error: "Neither `soffice` nor `libreoffice` is on PATH.",
    };
}

function buildHint(
    sofficeFound: boolean,
    testOk: boolean,
    testError: string | null,
): string | null {
    if (!sofficeFound) {
        return (
            "LibreOffice is not installed in the runtime container. " +
            "On Railway: confirm Nixpacks picked up backend/nixpacks.toml " +
            "(it includes the `libreoffice` package). On Docker: use the " +
            "Dockerfile in backend/ which installs libreoffice-core + " +
            "libreoffice-writer + the fonts-liberation + fonts-dejavu fonts."
        );
    }
    if (!testOk) {
        if (
            testError &&
            /font|libfont|fontconfig/i.test(testError)
        ) {
            return (
                "LibreOffice is installed but a font dependency is missing. " +
                "Install fonts-liberation and fonts-dejavu (Debian) or the " +
                "equivalent for your distro and redeploy."
            );
        }
        if (testError && /timeout|timed out/i.test(testError)) {
            return (
                "LibreOffice took too long to start. This usually means the " +
                "process can't write to its profile directory. Make sure /tmp " +
                "is writable and the user the backend runs as has a HOME set."
            );
        }
        return (
            "LibreOffice was found but a test conversion failed. See the " +
            "`test_conversion.error` field for the exact message and check " +
            "the Railway/host logs for matching stack traces from " +
            "libreoffice-convert."
        );
    }
    return null;
}

export async function checkConversionHealth(): Promise<ConversionHealth> {
    const lookup = await locateSoffice();

    const test = {
        ok: false,
        ms: 0,
        bytes: null as number | null,
        error: null as string | null,
    };

    if (lookup.path) {
        const start = Date.now();
        try {
            const docx = await buildTinyDocx();
            // docxToPdf spawns a fresh soffice each call — perfect for a
            // health check.
            const pdf = await docxToPdf(docx);
            test.ok = pdf.byteLength > 0;
            test.bytes = pdf.byteLength;
        } catch (err) {
            test.error = err instanceof Error ? err.message : String(err);
        } finally {
            test.ms = Date.now() - start;
        }
    }

    const ok = lookup.path !== null && test.ok;
    return {
        ok,
        soffice_path: lookup.path,
        soffice_version: lookup.version,
        test_conversion: test,
        lookup_error: lookup.error,
        hint: buildHint(lookup.path !== null, test.ok, test.error),
    };
}
