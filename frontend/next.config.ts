import type { NextConfig } from "next";

// Set NEXT_OUTPUT_MODE=standalone to produce a self-contained Node server
// build under .next/standalone. Used by the Dockerfile and any host that
// runs the app as a long-running Node process (Fly.io, Render, Railway,
// self-hosted, etc.). Left unset for `next dev`, `next start`, and the
// OpenNext Cloudflare build path.
const outputMode = process.env.NEXT_OUTPUT_MODE as
    | "standalone"
    | "export"
    | undefined;

const nextConfig: NextConfig = {
    /* config options here */
    reactCompiler: true,
    ...(outputMode ? { output: outputMode } : {}),
    async rewrites() {
        return [
            {
                source: "/sitemap.xml",
                destination: "/api/sitemap/sitemap.xml",
            },
            {
                source: "/sitemap_:slug.xml",
                destination: "/api/sitemap/sitemap_:slug.xml",
            },
        ];
    },
    skipTrailingSlashRedirect: true,
};

export default nextConfig;
