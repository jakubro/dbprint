/** One journey per page kind of the docs site, each with an image golden; any console error fails it. */

import { test as base, expect } from '@playwright/test'

const SCHEMA = '/s/production/arboretum.seedbank/'
const TABLE = '/t/production/arboretum.seedbank.accession/'

const test = base.extend<{ quiet: undefined }>({
  quiet: [
    async ({ page }, use) => {
      const problems: string[] = []

      page.on('console', message => {
        if (message.type() === 'error' || message.type() === 'warning') {
          problems.push(`${message.type()}: ${message.text()}`)
        }
      })
      page.on('pageerror', error => problems.push(`exception: ${error.message}`))
      page.on('requestfailed', request => problems.push(`failed: ${request.url()}`))
      page.on('response', response => {
        if (response.status() >= 400) {
          problems.push(`${response.status()}: ${response.url()}`)
        }
      })

      await use(undefined)

      expect(problems).toEqual([])
    },
    { auto: true },
  ],
})

test('Index: every table of the print, one row each', async ({ page }) => {
  await page.goto('/')
  await expect(page.locator('tbody tr[data-table]')).toHaveCount(10)
  await expect(page).toHaveScreenshot('index.png')
})

test('Search: the filter keeps the rows that name the text', async ({ page }) => {
  await page.goto('/')
  await page.fill('#q', 'accession')
  await expect(page.locator('tbody tr[data-table]:not([hidden])')).toHaveCount(2)
  await expect(page).toHaveScreenshot('search.png')

  await page.fill('#q', '')
  await expect(page.locator('tbody tr[data-table]:not([hidden])')).toHaveCount(10)
})

test('Schema: the tables of one schema', async ({ page }) => {
  await page.goto(SCHEMA)
  await expect(page.locator('main > h1').first()).toContainText('arboretum.seedbank')
  await expect(page.locator('[data-tab-panel="overview"] tbody tr')).toHaveCount(9)
  await expect(page).toHaveScreenshot('schema.png')
})

test('Table: the overview, then each tab in turn', async ({ page }) => {
  await page.goto(TABLE)
  await expect(page.locator('main > h1').first()).toContainText('arboretum.seedbank.accession')
  await expect(page).toHaveScreenshot('table.png')

  for (const tab of ['columns', 'relationships', 'ddl', 'context']) {
    await page.click(`.tab-btn[data-tab="${tab}"]`)
    await expect(page.locator(`[data-tab-panel="${tab}"]`)).toBeVisible()
    await expect(page.locator('[data-tab-panel]:visible')).toHaveCount(1)
  }
})

test('Diagram: the relationships of one table, drawn by Mermaid', async ({ page }) => {
  await page.goto(TABLE)
  const panel = page.locator('.chart-panel[data-zoomable]')
  await expect(panel.locator('pre.mermaid svg')).toBeVisible()
  await expect(panel.locator('pre.mermaid svg')).toContainText('taxon')
  await expect(panel).toHaveScreenshot('diagram.png')
})
