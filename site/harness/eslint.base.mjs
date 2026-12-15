/** ESLint config: JSDoc layout, spacing and casts, parsed by Babel so TS 7 stays the compiler. */

import babel from '@babel/eslint-parser'
import stylistic from '@stylistic/eslint-plugin'
import jsdoc from 'eslint-plugin-jsdoc'
import local from './eslint-rules.mjs'

/**
 * @param {string[]} plugins
 * @returns {import('eslint').Linter.Config['languageOptions']}
 */
const parsing = plugins => ({
  parser: babel,
  parserOptions: {
    requireConfigFile: false,
    babelOptions: { babelrc: false, configFile: false, parserOpts: { plugins } },
  },
})

export default [
  {
    ignores: [
      '**/node_modules/',
      '**/harness/',
      '**/dist/',
      '**/coverage/',
      '**/test-results/',
      '**/playwright-report/',
      '**/.astro/',
      '**/.venv*/',
    ],
  },
  {
    files: ['**/*.{js,jsx,mjs,cjs}'],
    languageOptions: parsing(['jsx']),
  },
  {
    files: ['**/*.{ts,mts,cts}'],
    languageOptions: parsing(['typescript']),
  },
  {
    files: ['**/*.tsx'],
    languageOptions: parsing(['typescript', 'jsx']),
  },
  {
    files: ['**/*.{js,jsx,mjs,cjs,ts,mts,cts,tsx}'],
    plugins: { jsdoc, '@stylistic': stylistic, local },
    rules: {
      'jsdoc/tag-lines': ['error', 'any', { startLines: 1 }],
      'jsdoc/lines-before-block': 'error',
      '@stylistic/padding-line-between-statements': [
        'error',
        { blankLine: 'always', prev: 'multiline-block-like', next: '*' },
        { blankLine: 'always', prev: '*', next: 'multiline-block-like' },
        { blankLine: 'any', prev: 'empty', next: '*' },
      ],
      'local/one-line-jsdoc': 'error',
      'local/note-in-jsdoc': 'error',
      'local/inline-param-type': 'error',
      'local/nested-cast': 'error',
      'local/narrowing-cast': 'error',
      'local/one-component-per-file': 'error',
      'local/one-class-per-file': 'error',
    },
  },
]
