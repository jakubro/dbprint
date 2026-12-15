/** Local ESLint rules beside eslint-plugin-jsdoc: one-line blocks, notes, inline param types, casts, one subject per file. */

import { existsSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'

const ONE_LINE_TAGS = new Set(['type', 'import', 'typedef', 'satisfies'])
const NULL_CALLS = new Set([
  'querySelector',
  'getElementById',
  'closest',
  'find',
  'findLast',
  'get',
  'getItem',
  'getAttribute',
  'getContext',
  'match',
  'exec',
  'at',
  'pop',
  'shift',
])
const NULL_PROPERTIES = new Set([
  'target',
  'currentTarget',
  'relatedTarget',
  'body',
  'activeElement',
  'parentElement',
  'parentNode',
  'firstChild',
  'lastChild',
  'nextSibling',
  'previousSibling',
  'firstElementChild',
  'lastElementChild',
  'nextElementSibling',
  'previousElementSibling',
])
const FUNCTIONS = new Set(['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression'])
const WHOLE_VALUE_PARENTS = new Set([
  'ExpressionStatement',
  'ReturnStatement',
  'ThrowStatement',
  'ExportDefaultDeclaration',
  'JSXExpressionContainer',
  'SpreadElement',
  'ArrayExpression',
])
const LINE_DIRECTIVE = /^(?:biome-ignore|eslint[- ]|audit-ignore|@ts-|[A-Z][A-Z-]*:|([-=#*~])\1)/
const TEST_FILE = /\.(test|spec)\.[cm]?[jt]sx?$|(^|\/)e2e\/(.*\/)?specs\//
const REASONS_FILE = '.concern-reasons.json'
const PRIVATE_COMPONENT_LINES = 30
const COMPONENT_WRAPPERS = new Set(['memo', 'forwardRef'])
/** @type {Map<string, { mtimeMs: number, reasons: Record<string, { subjects?: string }> }>} */
const reasonCache = new Map()

/**
 * @param {{ type: string, value: string }} comment
 * @returns {boolean}
 */
function isTypeComment(comment) {
  return (
    comment.type === 'Block' &&
    comment.value.startsWith('*') &&
    /@type\s*\{/.test(comment.value) &&
    !/@type\s*\{\s*const\s*\}/.test(comment.value)
  )
}

/**
 * @param {import('eslint').SourceCode} sourceCode
 * @param {any} node
 */
function castComment(sourceCode, node) {
  if (node.parent?.type === 'ChainExpression') {
    return null
  }

  const open = sourceCode.getTokenBefore(node)
  const close = sourceCode.getTokenAfter(node)

  if (open?.value !== '(' || close?.value !== ')') {
    return null
  }

  const before = sourceCode.getTokenBefore(open, { includeComments: true })

  return before && isTypeComment(before) ? before : null
}

/**
 * @param {import('eslint').Rule.RuleContext} context
 * @param {(node: any, comment: any) => void} handler
 * @returns {import('eslint').Rule.RuleListener}
 */
function onCasts(context, handler) {
  const { sourceCode } = context

  return {
    /** @param {any} node */
    '*'(node) {
      const comment = castComment(sourceCode, node)

      if (comment) {
        handler(node, comment)
      }
    },
  }
}

/**
 * @param {any} node
 * @returns {boolean}
 */
function isUnknownCast(node) {
  return node.type === 'TSAsExpression' && node.typeAnnotation.type === 'TSUnknownKeyword'
}

/**
 * @param {any} expression
 * @returns {any}
 */
function unwrap(expression) {
  let current = expression

  while (current) {
    if (
      current.type === 'ChainExpression' ||
      current.type === 'TSNonNullExpression' ||
      isUnknownCast(current)
    ) {
      current = current.expression
    } else if (current.type === 'AwaitExpression') {
      current = current.argument
    } else {
      break
    }
  }

  return current
}

/**
 * @param {import('eslint').SourceCode} sourceCode
 * @param {any} node
 * @returns {boolean}
 */
function isCatchVariable(sourceCode, node) {
  /** @type {import('eslint').Scope.Scope | null} */
  let scope = sourceCode.getScope(node)

  while (scope) {
    const variable = scope.set.get(node.name)

    if (variable) {
      return variable.defs.some(definition => definition.type === 'CatchClause')
    }

    scope = scope.upper
  }

  return false
}

/**
 * @param {import('eslint').SourceCode} sourceCode
 * @param {any} operand
 * @returns {string | null}
 */
function nullProducer(sourceCode, operand) {
  const expression = unwrap(operand)

  if (expression?.type === 'Identifier' && isCatchVariable(sourceCode, expression)) {
    return `the catch variable ${expression.name}`
  }

  if (expression?.type === 'MemberExpression') {
    return !expression.computed && NULL_PROPERTIES.has(expression.property.name)
      ? `.${expression.property.name}`
      : null
  }

  if (expression?.type !== 'CallExpression') {
    return null
  }

  const callee = unwrap(expression.callee)

  if (
    callee?.type === 'MemberExpression' &&
    !callee.computed &&
    NULL_CALLS.has(callee.property.name)
  ) {
    return `${callee.property.name}()`
  }

  return null
}

/** @type {import('eslint').Rule.RuleModule} */
const oneLineJsdoc = {
  meta: {
    type: 'layout',
    fixable: 'whitespace',
    schema: [],
    messages: {
      expand:
        'A one-line JSDoc block holds only @type, @import, @typedef or @satisfies; write the {{tag}} block as multi-line.',
    },
  },
  create(context) {
    const { sourceCode } = context

    return {
      Program() {
        for (const comment of sourceCode.getAllComments()) {
          const { loc } = comment

          if (
            comment.type !== 'Block' ||
            !loc ||
            !comment.value.startsWith('*') ||
            loc.start.line !== loc.end.line
          ) {
            continue
          }

          const text = comment.value.slice(1).trim()
          const tag = /^@([A-Za-z][\w-]*)/.exec(text)?.[1]

          if (!tag || ONE_LINE_TAGS.has(tag)) {
            continue
          }

          const line = sourceCode.lines[loc.start.line - 1]
          const indent = line.slice(0, line.length - line.trimStart().length)
          const alone =
            line.slice(0, loc.start.column).trim() === '' &&
            line.slice(loc.end.column).trim() === ''

          context.report({
            loc,
            messageId: 'expand',
            data: { tag: `@${tag}` },
            fix: alone
              ? fixer =>
                  fixer.replaceText(comment, ['/**', ` * ${text}`, ' */'].join(`\n${indent}`))
              : null,
          })
        }
      },
    }
  },
}

/** @type {import('eslint').Rule.RuleModule} */
const noteInJsdoc = {
  meta: {
    type: 'layout',
    fixable: 'code',
    schema: [],
    messages: {
      fold: 'A line comment above a JSDoc block belongs in the block, as its description.',
    },
  },
  create(context) {
    const { sourceCode } = context

    /**
     * @param {any} comment
     * @returns {boolean}
     */
    function startsLine(comment) {
      const line = sourceCode.lines[comment.loc.start.line - 1]

      return line.slice(0, comment.loc.start.column).trim() === ''
    }

    return {
      Program() {
        for (const block of sourceCode.getAllComments()) {
          const { loc, range } = block

          if (
            block.type !== 'Block' ||
            !loc ||
            !range ||
            !block.value.startsWith('*') ||
            loc.start.line === loc.end.line ||
            !startsLine(block)
          ) {
            continue
          }

          /** @type {any[]} */
          const run = []
          let gap = 2
          let before = sourceCode.getTokenBefore(block, { includeComments: true })

          while (
            before?.type === 'Line' &&
            before.loc &&
            (run[0]?.loc ?? loc).start.line - before.loc.end.line <= gap &&
            startsLine(before)
          ) {
            run.unshift(before)
            gap = 1
            before = sourceCode.getTokenBefore(before, { includeComments: true })
          }

          const notes = run.map(comment => comment.value.replace(/^ /, '').trimEnd())

          if (!run.length || notes.some(note => LINE_DIRECTIVE.test(note))) {
            continue
          }

          const indent = sourceCode.lines[loc.start.line - 1].slice(0, loc.start.column)
          const [head, ...rest] = block.value.slice(1).split('\n')
          const opening = head.trim()
          const first = [opening, ...rest.map(row => row.replace(/^\s*\*?/, '').trim())].find(
            text => text !== '',
          )
          const description = [...notes, ...(first?.startsWith('@') ? [''] : []), opening]
            .filter((text, index, all) => text !== '' || index < all.length - 1)
            .map(text => (text ? ` * ${text}` : ' *'))
          const folded = ['/**', ...description, ...rest.map(row => row.replace(/^\s*/, ' '))]

          context.report({
            loc: { start: run[0].loc.start, end: run[run.length - 1].loc.end },
            messageId: 'fold',
            fix: fixer =>
              fixer.replaceTextRange(
                [run[0].range[0], range[1]],
                `${folded.join(`\n${indent}`)}*/`,
              ),
          })
        }
      },
    }
  },
}

/** @type {import('eslint').Rule.RuleModule} */
const inlineParamType = {
  meta: {
    type: 'suggestion',
    schema: [],
    messages: {
      inline: 'A named function types its parameters in its own JSDoc block, not inline.',
    },
  },
  create(context) {
    const { sourceCode } = context

    /**
     * @param {any} node
     * @returns {boolean}
     */
    function isNamed(node) {
      const parent = node.parent

      if (node.type === 'FunctionDeclaration') {
        return true
      }

      return (
        (parent.type === 'VariableDeclarator' && parent.init === node) ||
        (parent.type === 'AssignmentExpression' && parent.right === node) ||
        ((parent.type === 'MethodDefinition' || parent.type === 'PropertyDefinition') &&
          parent.value === node)
      )
    }

    /** @param {any} node */
    function check(node) {
      if (!isNamed(node)) {
        return
      }

      for (const param of node.params) {
        const comment = sourceCode
          .getCommentsBefore(param)
          .find(candidate => isTypeComment(candidate))

        if (comment?.loc) {
          context.report({ loc: comment.loc, messageId: 'inline' })
        }
      }
    }

    return {
      FunctionDeclaration: check,
      FunctionExpression: check,
      ArrowFunctionExpression: check,
    }
  },
}

/** @type {import('eslint').Rule.RuleModule} */
const nestedCast = {
  meta: {
    type: 'suggestion',
    schema: [],
    messages: {
      middle:
        'A cast sits inside a larger expression; copy the value into a typed declaration first.',
      several: 'An expression carries several casts; split it into statements.',
    },
  },
  create(context) {
    /** @type {Map<any, any[]>} */
    const groups = new Map()

    /**
     * @param {any} node
     * @returns {boolean}
     */
    function wholeValue(node) {
      const parent = node.parent

      switch (parent.type) {
        case 'VariableDeclarator':
          return parent.init === node
        case 'AssignmentExpression':
          return parent.right === node
        case 'ArrowFunctionExpression':
          return parent.body === node
        case 'CallExpression':
        case 'NewExpression':
          return parent.arguments.includes(node)
        case 'Property':
          return parent.value === node
        default:
          return WHOLE_VALUE_PARENTS.has(parent.type)
      }
    }

    /**
     * @param {any} node
     * @returns {any}
     */
    function root(node) {
      let current = node

      while (
        current.parent &&
        !FUNCTIONS.has(current.parent.type) &&
        !/(Statement|Declaration|Declarator|Program|JSXExpressionContainer|ClassBody)$/.test(
          current.parent.type,
        )
      ) {
        current = current.parent
      }

      return current
    }

    return {
      ...onCasts(context, (node, comment) => {
        if (!wholeValue(node)) {
          context.report({ loc: comment.loc, messageId: 'middle' })
        }

        const key = root(node)
        groups.set(key, [...(groups.get(key) ?? []), comment])
      }),
      'Program:exit'() {
        for (const comments of groups.values()) {
          for (const comment of comments.slice(1)) {
            context.report({ loc: comment.loc, messageId: 'several' })
          }
        }
      },
    }
  },
}

/** @type {import('eslint').Rule.RuleModule} */
const narrowingCast = {
  meta: {
    type: 'problem',
    schema: [],
    messages: {
      narrowing:
        'This cast claims {{what}} is present or narrower than it is; check it (an explicit throw naming what is missing, or instanceof) or tolerate its absence.',
      nonNull:
        'A non-null assertion claims the value is present; check it (an explicit throw naming what is missing) or tolerate its absence.',
    },
  },
  create(context) {
    if (TEST_FILE.test(context.filename.replaceAll('\\', '/'))) {
      return {}
    }

    const { sourceCode } = context

    return {
      ...onCasts(context, (node, comment) => {
        const what = nullProducer(sourceCode, node)

        if (what) {
          context.report({ loc: comment.loc, messageId: 'narrowing', data: { what } })
        }
      }),
      /** @param {any} node */
      TSAsExpression(node) {
        const what = isUnknownCast(node) ? null : nullProducer(sourceCode, node.expression)

        if (what) {
          context.report({ node, messageId: 'narrowing', data: { what } })
        }
      },
      /** @param {any} node */
      TSTypeAssertion(node) {
        const what = nullProducer(sourceCode, node.expression)

        if (what) {
          context.report({ node, messageId: 'narrowing', data: { what } })
        }
      },
      /** @param {any} node */
      TSNonNullExpression(node) {
        context.report({ node, messageId: 'nonNull' })
      },
    }
  },
}

/**
 * @param {string} path
 * @returns {Record<string, { subjects?: string }>}
 */
function readReasons(path) {
  const { mtimeMs } = statSync(path)
  const cached = reasonCache.get(path)

  if (cached?.mtimeMs === mtimeMs) {
    return cached.reasons
  }

  const reasons = JSON.parse(readFileSync(path, 'utf8'))
  reasonCache.set(path, { mtimeMs, reasons })

  return reasons
}

/**
 * @param {string} filename
 * @returns {string}
 */
function subjectsReason(filename) {
  for (let dir = dirname(filename); ; dir = dirname(dir)) {
    const candidate = join(dir, REASONS_FILE)

    if (existsSync(candidate)) {
      const key = relative(dir, filename).replaceAll('\\', '/')

      return (readReasons(candidate)[key]?.subjects ?? '').trim()
    }

    if (dirname(dir) === dir) {
      return ''
    }
  }
}

/**
 * @param {any} expression
 * @returns {boolean}
 */
function isComponentValue(expression) {
  const value =
    expression?.type === 'TSAsExpression' || expression?.type === 'TSSatisfiesExpression'
      ? expression.expression
      : expression

  if (value?.type === 'ArrowFunctionExpression' || value?.type === 'FunctionExpression') {
    return true
  }

  const callee = value?.type === 'CallExpression' ? value.callee : null
  const name = callee?.type === 'MemberExpression' ? callee.property.name : callee?.name

  return COMPONENT_WRAPPERS.has(name)
}

/**
 * @param {string} name
 * @returns {boolean}
 */
function isComponentName(name) {
  return /^[A-Z]\w*$/.test(name) && /[a-z]/.test(name)
}

/**
 * @param {any} program
 * @returns {{ name: string, node: any }[]}
 */
function countedComponents(program) {
  const exportedNames = new Set()
  /** @type {{ name: string, node: any, exported: boolean }[]} */
  const found = []

  for (const statement of program.body) {
    const isExport =
      statement.type === 'ExportNamedDeclaration' || statement.type === 'ExportDefaultDeclaration'
    const declaration = isExport ? statement.declaration : statement

    for (const specifier of statement.specifiers ?? []) {
      exportedNames.add(specifier.local.name)
    }

    if (declaration?.type === 'Identifier') {
      exportedNames.add(declaration.name)
    } else if (declaration?.type === 'FunctionDeclaration' && declaration.id) {
      found.push({ name: declaration.id.name, node: declaration, exported: isExport })
    } else if (declaration?.type === 'VariableDeclaration') {
      for (const declarator of declaration.declarations) {
        if (declarator.id.type === 'Identifier' && isComponentValue(declarator.init)) {
          found.push({ name: declarator.id.name, node: declarator.init, exported: isExport })
        }
      }
    }
  }

  return found
    .filter(
      ({ name, node, exported }) =>
        isComponentName(name) &&
        (exported ||
          exportedNames.has(name) ||
          node.loc.end.line - node.loc.start.line + 1 > PRIVATE_COMPONENT_LINES),
    )
    .map(({ name, node }) => ({ name, node }))
}

/**
 * @param {any} program
 * @returns {{ name: string, node: any }[]}
 */
function countedClasses(program) {
  const errors = new Set(['Error'])
  /** @type {{ name: string, node: any }[]} */
  const counted = []

  for (const statement of program.body) {
    const declaration = statement.type.startsWith('Export') ? statement.declaration : statement

    if (declaration?.type !== 'ClassDeclaration' || !declaration.id) {
      continue
    }

    if (declaration.superClass?.type === 'Identifier' && errors.has(declaration.superClass.name)) {
      errors.add(declaration.id.name)
    } else {
      counted.push({ name: declaration.id.name, node: declaration })
    }
  }

  return counted
}

const COUNTERS = [
  {
    plural: 'components',
    applies: /** @param {string} filename */ filename =>
      /\.[jt]sx$/.test(filename) && !TEST_FILE.test(filename),
    count: countedComponents,
  },
  {
    plural: 'classes',
    applies: /** @param {string} filename */ filename => !TEST_FILE.test(filename),
    count: countedClasses,
  },
]

/**
 * @param {number} index
 * @returns {import('eslint').Rule.RuleModule}
 */
function oneSubjectPerFile(index) {
  const { plural, applies, count } = COUNTERS[index]

  return {
    meta: {
      type: 'problem',
      schema: [],
      messages: {
        several: `The file holds {{total}} ${plural} ({{names}}); keep one, or accept the file in ${REASONS_FILE} with a reason.`,
        stale: `${REASONS_FILE} accepts this file for several subjects, but it holds one; remove the entry.`,
      },
    },
    create(context) {
      const filename = context.filename.replaceAll('\\', '/')

      if (!applies(filename)) {
        return {}
      }

      return {
        /** @param {any} program */
        Program(program) {
          const counted = count(program)
          const accepted = subjectsReason(context.filename) !== ''

          if (counted.length > 1 && !accepted) {
            context.report({
              node: counted[1].node,
              messageId: 'several',
              data: {
                total: String(counted.length),
                names: counted.map(({ name, node }) => `${name}:${node.loc.start.line}`).join(', '),
              },
            })
          } else if (accepted && index === COUNTERS.findIndex(own => own.applies(filename))) {
            const several = COUNTERS.some(
              other => other.applies(filename) && other.count(program).length > 1,
            )

            if (!several) {
              context.report({ loc: { line: 1, column: 0 }, messageId: 'stale' })
            }
          }
        },
      }
    },
  }
}

export default {
  meta: { name: 'local' },
  rules: {
    'one-line-jsdoc': oneLineJsdoc,
    'note-in-jsdoc': noteInJsdoc,
    'inline-param-type': inlineParamType,
    'nested-cast': nestedCast,
    'narrowing-cast': narrowingCast,
    'one-component-per-file': oneSubjectPerFile(0),
    'one-class-per-file': oneSubjectPerFile(1),
  },
}
