import { mkdirSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

import vue from '@vitejs/plugin-vue';
import { defineConfig } from 'vite';

const GLOBAL_VAR = 'NovusPlugin_wecom_admin_login';

function files(root: string, prefix = ''): string[] {
  const result: string[] = [];
  for (const item of readdirSync(root, { withFileTypes: true })) {
    const relative = prefix ? `${prefix}/${item.name}` : item.name;
    const absolute = resolve(root, item.name);
    if (item.isDirectory()) result.push(...files(absolute, relative));
    else if (statSync(absolute).isFile()) result.push(relative);
  }
  return result.sort();
}

export default defineConfig({
  plugins: [vue(), {
    name: 'wecom-login-release-manifest',
    closeBundle() {
      const dist = resolve(__dirname, 'dist');
      mkdirSync(dist, { recursive: true });
      const output = files(dist).filter((file) => file !== 'plugin.manifest.json');
      writeFileSync(resolve(dist, 'plugin.manifest.json'), `${JSON.stringify({
        format: 'novus.plugin.release.v1',
        entry: 'index.js',
        global_var: GLOBAL_VAR,
        css: output.filter((file) => file.endsWith('.css')),
        assets: output.filter((file) => file !== 'index.js' && !file.endsWith('.css')),
      }, null, 2)}\n`);
    },
  }],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    lib: {
      entry: resolve(__dirname, 'src/index.ts'),
      name: GLOBAL_VAR,
      formats: ['umd'],
      fileName: () => 'index.js',
    },
    rollupOptions: {
      external: ['vue', 'vue-router', 'ant-design-vue', '@novus/plugin-shared'],
      output: {
        globals: {
          vue: 'Vue',
          'vue-router': 'VueRouter',
          'ant-design-vue': 'AntDesignVue',
          '@novus/plugin-shared': 'NovusPluginShared',
        },
      },
    },
  },
});
