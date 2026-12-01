/** The route a markdown file is published at, for the site's page ids and its link rewrite. */
const PLUGIN_SKILL_RE = /^\.\.\/plugin\/skills\/([^/]+)\/SKILL\.md$/

export function publishedRoute(docsRelative) {
  const skill = PLUGIN_SKILL_RE.exec(docsRelative)

  if (skill) {
    return `examples/skill/${skill[1]}`
  }

  return docsRelative.startsWith('..') ? null : docsRelative.replace(/\.md$/, '').toLowerCase()
}
