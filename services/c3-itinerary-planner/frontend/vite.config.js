import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  return {
    esbuild: { jsx: 'automatic' },
    server: {
      host: '127.0.0.1',
      proxy: {
        '/api': {
          target: env.C3_API_TARGET || 'http://127.0.0.1:8003',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
          // Optimization can take longer than a normal web request.
          proxyTimeout: 300000,
          timeout: 300000,
        },
        '/c2-api': {
          target: env.C2_API_TARGET || 'http://127.0.0.1:8002',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/c2-api/, ''),
          proxyTimeout: 45000,
          timeout: 45000,
        },
      },
    },
  };
});
