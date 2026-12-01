/** Astro's console logger, failing the build on any warning but Starlight's optional lookups. */
import nodeLogger from 'astro/logger/node'

/**
 * Each build, Starlight reads its optional i18n collection and a 404 docs entry, else its defaults.
 * It mutes the first through console.warn, which Astro's logger does not write through.
 */
const STARLIGHT_LOOKUPS = new Set([
  'The collection "i18n" does not exist or is empty. Please check your content config file for errors.',
  'Entry docs → 404 was not found.',
])

export default function failingOnWarning(config) {
  const destination = nodeLogger(config)
  let warned = false

  return {
    write(event) {
      if (event.level === 'warn' && STARLIGHT_LOOKUPS.has(event.message)) {
        return
      }

      if (event.level === 'warn' && !warned) {
        warned = true
        // Astro ends a finished build with process.exit(0); an exit listener still sets the code.
        process.once('exit', () => {
          process.stderr.write('The site build printed a warning, which fails it.\n')
          process.exitCode = 1
        })
      }

      destination.write(event)
    },
  }
}
