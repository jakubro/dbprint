/** The dbprint docs site: its sidebar, landing-page demo and published routes. */
import { defineSite } from './harness/define-site.mjs'
import { publishedRoute } from './src/published-route.mjs'

// The reference example's own print root, which every one of its prose pages routes under.
const EXAMPLE = 'format/v1/examples/production/prints/production'

// Ordered by what a reader needs first - a task before a schema, never alphabetically.
const SIDEBAR = [
  {
    label: 'Start',
    items: [
      { label: 'What dbprint is', slug: 'index' },
      { label: 'Your first print', slug: 'start' },
    ],
  },
  {
    label: 'Guides',
    items: [
      { label: 'Choosing what to profile', slug: 'guide/scoping' },
      { label: 'Withholding cell values', slug: 'guide/redaction' },
      { label: 'Annotating a print', slug: 'guide/annotations' },
      { label: 'Tracking drift', slug: 'guide/drift' },
      { label: 'Gating CI', slug: 'guide/ci' },
      { label: 'Browsing a print', slug: 'guide/browsing' },
      { label: 'Giving a print to an agent', slug: 'guide/agents' },
      { label: 'When something goes wrong', slug: 'guide/troubleshooting' },
      {
        label: 'The packaged agent skills',
        collapsed: true,
        items: [
          { label: 'The reading skill', slug: 'examples/skill/dbprint' },
          { label: 'The annotation skill', slug: 'examples/skill/dbprint-annotate' },
        ],
      },
    ],
  },
  {
    label: 'Adapters',
    items: [
      { label: 'duckdb', slug: 'adapters/duckdb' },
      { label: 'SQLite', slug: 'adapters/sqlite' },
      { label: 'PostgreSQL', slug: 'adapters/postgres' },
      { label: 'MySQL', slug: 'adapters/mysql' },
      { label: 'ClickHouse', slug: 'adapters/clickhouse' },
      { label: 'Redshift', slug: 'adapters/redshift' },
      { label: 'Snowflake', slug: 'adapters/snowflake' },
      { label: 'Databricks', slug: 'adapters/databricks' },
      { label: 'BigQuery', slug: 'adapters/bigquery' },
    ],
  },
  {
    label: 'Producing dbprint output',
    items: [{ label: 'Emitting a conforming print', slug: 'producers' }],
  },
  {
    label: 'Reference',
    items: [
      { label: 'Configuration', slug: 'config' },
      { label: 'Command line', slug: 'cli' },
      { label: 'Assertions', slug: 'assertions' },
      { label: 'MCP server', slug: 'mcp' },
      { label: 'Conformance codes', slug: 'reference/conformance' },
      { label: 'Statistics required-field matrix', slug: 'reference/statistics-matrix' },
      { label: 'Format specification v1', slug: 'format/v1/spec' },
      {
        label: 'Reference example',
        collapsed: true,
        items: [
          { label: 'The example print', slug: 'format/v1/examples/readme' },
          { label: 'Its consumer guide', slug: `${EXAMPLE}/reading` },
          { label: 'accession', slug: `${EXAMPLE}/arboretum/seedbank/accession/description` },
          { label: 'collector', slug: `${EXAMPLE}/arboretum/seedbank/collector/description` },
          {
            label: 'germination_trial',
            slug: `${EXAMPLE}/arboretum/seedbank/germination_trial/description`,
          },
          { label: 'taxon', slug: `${EXAMPLE}/arboretum/seedbank/taxon/description` },
          { label: 'The vocabulary example', slug: 'format/v1/examples/vocabulary/readme' },
          {
            label: 'Its consumer guide',
            slug: 'format/v1/examples/vocabulary/prints/vocabulary/reading',
          },
        ],
      },
    ],
  },
  {
    label: 'Internal',
    collapsed: true,
    items: [
      { label: 'Architecture', slug: 'architecture' },
      { label: 'Contributor guidelines', slug: 'guidelines' },
    ],
  },
]

export default defineSite({
  title: 'dbprint',
  base: '/dbprint',
  repository: 'https://github.com/jakubro/dbprint',
  sidebar: SIDEBAR,
  publishedRoute,
  // Adds the demo recording above the landing page prose; other routes fall through as-is.
  components: { MarkdownContent: './src/components/MarkdownContent.astro' },
  // Mermaid 12's 120 px default wraps labels again past the line breaks their authors wrote.
  mermaidConfig: { flowchart: { wrappingWidth: 200 } },
})
