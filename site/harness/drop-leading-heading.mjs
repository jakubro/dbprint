/** Removes each page's own leading H1, which the synthesized Starlight title duplicates. */
export function dropLeadingHeading() {
  return (tree) => {
    const first = tree.children[0]

    if (first?.type === 'heading' && first.depth === 1) {
      tree.children.shift()
    }
  }
}
