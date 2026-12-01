const API_URL = process.env.API_URL || "http://localhost:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  // O navegador fala só com o Next (mesma origem); o Next repassa /api ao backend.
  // Assim o cookie de sessão é httpOnly + SameSite=Strict, sem CORS.
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${API_URL}/api/:path*` }];
  },
  poweredByHeader: false,
};

export default nextConfig;
