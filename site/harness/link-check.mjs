/** Checks every href, fragment, source and repository path of a finished build against the built site. */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HREF_RE = /href="([^"]+)"/g
/**
 * The leading whitespace is what keeps srcset out.
 * href needs no such guard, since no attribute name ends in it.
 */
const SRC_RE = /\ssrc="([^"]+)"/g
const ID_RE = /\sid="([^"]+)"/g
const REPO_TARGET_RE = /^(tree|blob)\/([^/]+)\/(.+)$/

export function linkCheck(options) {
  return {
    name: 'link-check',
    hooks: {
      'astro:build:done': ({ dir, logger }) => {
        const { pages, failures } = checkBuild({ ...options, dist: fileURLToPath(dir) })

        if (failures.length > 0) {
          for (const failure of failures) {
            logger.error(failure)
          }

          throw new Error(`${failures.length} link check failure(s)`)
        }

        logger.info(`clean: ${pages} page(s), zero dangling targets`)
      },
    },
  }
}

export function checkBuild({ dist, base, repository, ref, repoRoot }) {
  const files = allFiles(dist)
  const routes = new Set(files.map((file) => routeFor(base, dist, file)))
  const pages = files.filter((file) => file.endsWith('.html'))
  const idsByRoute = new Map(
    pages.map((file) => [
      routeFor(base, dist, file),
      new Set([...readFileSync(file, 'utf-8').matchAll(ID_RE)].map((match) => match[1])),
    ]),
  )
  const failures = []

  for (const file of pages) {
    const html = readFileSync(file, 'utf-8')
    const fail = (message) => failures.push(`${path.relative(dist, file)}: ${message}`)

    for (const [, href] of html.matchAll(HREF_RE)) {
      const repoTarget = repositoryTarget(href, repository, ref)

      if (repoTarget) {
        const stats = statSync(path.join(repoRoot, repoTarget.relative), { throwIfNoEntry: false })

        if (!stats) {
          fail(`repository link names a path not in the repository: ${href}`)
        } else if (stats.isDirectory() !== (repoTarget.kind === 'tree')) {
          const actual = stats.isDirectory() ? 'directory' : 'file'

          fail(`repository link says ${repoTarget.kind} for a ${actual}: ${href}`)
        }

        continue
      }

      if (!href.startsWith(base)) {
        continue
      }

      const [hrefPath, hash] = href.split('#')

      if (hrefPath.endsWith('.md')) {
        fail(`href ends in .md: ${href}`)
        continue
      }

      const resolved = resolve(routes, hrefPath)

      if (!resolved) {
        fail(`dangling link target: ${href}`)
        continue
      }

      if (hash && resolved.endsWith('.html') && !idsByRoute.get(resolved)?.has(hash)) {
        fail(`dangling anchor #${hash} on ${resolved}`)
      }
    }

    // An image or script naming a file the build never emitted ships silently otherwise.
    for (const [, src] of html.matchAll(SRC_RE)) {
      if (src.startsWith(base) && !resolve(routes, src)) {
        fail(`dangling source: ${src}`)
      }
    }
  }

  return { pages: pages.length, failures }
}

function allFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? allFiles(path.join(dir, entry.name)) : [path.join(dir, entry.name)],
  )
}

function routeFor(base, dist, file) {
  return `${base}/${path.relative(dist, file).replace(/\\/g, '/')}`
}

function repositoryTarget(href, repository, ref) {
  if (!href.startsWith(`${repository}/`)) {
    return null
  }

  const match = REPO_TARGET_RE.exec(href.slice(repository.length + 1))

  return match && match[2] === ref ? { kind: match[1], relative: match[3] } : null
}

function resolve(routes, hrefPath) {
  if (routes.has(hrefPath)) {
    return hrefPath
  }

  const indexed = hrefPath.endsWith('/') ? `${hrefPath}index.html` : `${hrefPath}/index.html`

  return routes.has(indexed) ? indexed : null
}
