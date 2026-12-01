/** The Astro configuration of a Starlight docs site; a site passes its title, base, repository and sidebar. */
import { fileURLToPath } from 'node:url'

import { unified } from '@astrojs/markdown-remark'
import starlight from '@astrojs/starlight'
import { defineConfig } from 'astro/config'
import mermaid from 'astro-mermaid'
import starlightThemeRapide from 'starlight-theme-rapide'

import { dropLeadingHeading } from './drop-leading-heading.mjs'
import { linkCheck } from './link-check.mjs'
import { rewriteMarkdownLinks } from './rewrite-markdown-links.mjs'

const SITE = 'https://jakubro.github.io'
const DOCS_ROOT = fileURLToPath(new URL('../../docs', import.meta.url))
const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url))

export function defineSite({
  title,
  base,
  repository,
  sidebar,
  ref = 'main',
  remarkPlugins = [],
  components = {},
  customCss = [],
  publishedRoute,
  mermaidConfig,
}) {
  const links = { docsRoot: DOCS_ROOT, repoRoot: REPO_ROOT, base, repository, ref }

  return defineConfig({
    site: SITE,
    base,
    trailingSlash: 'always',
    logger: { entrypoint: './harness/logger.mjs' },
    // A budget, not Vite's 500 kB: mermaid's layout engine, loaded on demand, is one module past it.
    vite: { build: { chunkSizeWarningLimit: 1500 } },
    markdown: {
      processor: unified({
        smartypants: false,
        remarkPlugins: [
          dropLeadingHeading,
          [rewriteMarkdownLinks, { ...links, publishedRoute }],
          ...remarkPlugins,
        ],
      }),
    },
    integrations: [
      // Claims fenced mermaid blocks before Starlight's renderer sees them, so it must stay first.
      mermaid({ autoTheme: true, mermaidConfig }),
      starlight({
        title,
        plugins: [starlightThemeRapide()],
        components: { ThemeProvider: './harness/ThemeProvider.astro', ...components },
        // Code-block styles are inlined, not emitted: trailingSlash "always" breaks their route.
        // The dev server never matches /_astro/ec.<hash>.css/, so code blocks would lose styling.
        expressiveCode: { emitExternalStylesheet: false },
        sidebar,
        customCss: ['./harness/custom.css', ...customCss],
        social: [{ icon: 'github', label: 'GitHub', href: repository }],
      }),
      linkCheck({ base, repository, ref, repoRoot: REPO_ROOT }),
    ],
  })
}
