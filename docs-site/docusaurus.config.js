// @ts-check
import fs from 'node:fs'
import path from 'node:path'
import { themes } from 'prism-react-renderer'

/** ```python file=examples/quickstart.py : the page shows the file that CI runs, so it cannot go stale. */
function includeFiles() {
  return (tree) => {
    const walk = (node) => {
      const file = node.type === 'code' && /(?:^|\s)file=(\S+)/.exec(node.meta ?? '')?.[1]
      if (file) {
        node.value = fs.readFileSync(path.join(process.cwd(), file), 'utf8').trimEnd()
        node.meta = `title="docs-site/${file}"`
      }
      node.children?.forEach(walk)
    }
    walk(tree)
  }
}

/** @type {import('@docusaurus/types').Config} */
export default {
  title: 'Drone MatrX',
  tagline: 'Developer documentation and operator handbook',
  favicon: 'img/favicon.svg',
  // GitHub Pages serves the site under /<repository>/ : set DOCS_URL and DOCS_BASE_URL there.
  url: process.env.DOCS_URL ?? 'http://localhost:3001',
  baseUrl: process.env.DOCS_BASE_URL ?? '/',
  onBrokenLinks: 'throw',
  onBrokenAnchors: 'throw',
  markdown: { format: 'detect', hooks: { onBrokenMarkdownLinks: 'throw', onBrokenMarkdownImages: 'throw' } },
  i18n: { defaultLocale: 'en', locales: ['en'] },
  presets: [
    [
      'classic',
      /** @type {import('@docusaurus/preset-classic').Options} */
      ({
        docs: { routeBasePath: '/', sidebarPath: './sidebars.js', beforeDefaultRemarkPlugins: [includeFiles] },
        blog: false,
        theme: { customCss: './src/css/custom.css' },
      }),
    ],
  ],
  themeConfig: /** @type {import('@docusaurus/preset-classic').ThemeConfig} */ ({
    colorMode: { respectPrefersColorScheme: true },
    navbar: {
      title: 'Drone MatrX',
      logo: { alt: 'Drone MatrX', src: 'img/logo.png' },
      items: [
        { type: 'docSidebar', sidebarId: 'developer', label: 'Developers' },
        { type: 'docSidebar', sidebarId: 'handbook', label: 'Operator handbook' },
        { to: '/developer/api', label: 'API reference', position: 'right' },
      ],
    },
    footer: { style: 'dark', copyright: 'Drone MatrX documentation. Written for API version 1.' },
    docs: { sidebar: { hideable: true } },
    tableOfContents: { minHeadingLevel: 2, maxHeadingLevel: 3 },
    prism: { theme: themes.github, darkTheme: themes.vsDark, additionalLanguages: ['bash', 'json', 'powershell', 'python'] },
  }),
}
