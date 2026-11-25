import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The Python launcher serves this export together with the same-origin workbench API.
  output: "export",
};

export default nextConfig;
