/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Static export: `next build` writes plain files to `out/` (no Node server needed).
  // The app is fully client-side and calls the API directly from the browser, so
  // any static file server works (see frontend/Dockerfile + Caddyfile).
  // `npm run dev` is unaffected.
  output: "export",
};

export default nextConfig;
