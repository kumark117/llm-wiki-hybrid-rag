/** All browser calls go through Next so the session cookie stays same-origin. Backend binds 127.0.0.1 only. */
export default {
  async rewrites() {
    return [
      { source: "/api/:path*", destination: "http://127.0.0.1:8000/api/:path*" },
      { source: "/health", destination: "http://127.0.0.1:8000/health" },
    ];
  },
};
