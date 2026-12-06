const API_URL = process.env.API_URL || "http://localhost:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // O navegador fala só com o Next (mesma origem); o Next repassa /api ao backend.
  // Assim o cookie de sessão é httpOnly + SameSite=Strict, sem CORS.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }];
  },
  poweredByHeader: false,
  // O assistente de IA e o backup manual podem levar mais de 30 s (limite padrão do repasse).
  experimental: { proxyTimeout: 300_000 },
};

export default nextConfig;
