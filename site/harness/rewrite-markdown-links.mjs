/** Rewrites a relative markdown link to its published route, or to a repository URL. */
import path from 'node:path'

/**
 * `publishedRoute(docsRelative)` may route a .md target the default rule sends to the repository.
 * Returning null leaves the target to the default rule.
 */
export function rewriteMarkdownLinks({
  docsRoot,
  repoRoot,
  base,
  repository,
  ref,
  publishedRoute = () => null,
}) {
  return (tree, file) => {
    for (const link of links(tree)) {
      const [target, hash] = link.url.split('#')

      if (!target || target.startsWith('http')) {
        continue
      }

      const absolute = path.resolve(path.dirname(file.path), target)
      const docsRelative = path.relative(docsRoot, absolute)
      const suffix = hash ? `#${hash}` : ''
      const route = target.endsWith('.md')
        ? (publishedRoute(docsRelative) ?? docsRoute(docsRelative))
        : null

      if (route !== null) {
        link.url = `${base}/${route}${route ? '/' : ''}${suffix}`
        continue
      }

      const repoRelative = path.relative(repoRoot, absolute)

      if (repoRelative.startsWith('..')) {
        throw new Error(`${file.path}: link target escapes the repository: ${link.url}`)
      }

      // A trailing slash names which of git's two path views this is; the link check verifies it.
      const kind = target.endsWith('/') ? 'tree' : 'blob'

      link.url = `${repository}/${kind}/${ref}/${repoRelative}${suffix}`
    }
  }
}

function* links(node) {
  if (node.type === 'link') {
    yield node
  }

  for (const child of node.children ?? []) {
    yield* links(child)
  }
}

/** An index page is served from its directory, so index.md is the site root, not /index/. */
function docsRoute(docsRelative) {
  return docsRelative.startsWith('..')
    ? null
    : docsRelative
        .replace(/\.md$/, '')
        .toLowerCase()
        .replace(/(^|\/)index$/, '')
}
