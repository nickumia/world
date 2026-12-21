// What Astro (Vite) provides at build time, for the type check only
// (tsconfig.json here), so it needn't install the whole site.

// `import raw from './page.html?raw'`: the file's text.
declare module '*?raw' {
  const text: string;
  export default text;
}

interface ImportMeta {
  readonly env: Record<string, string | boolean | undefined>;
}
