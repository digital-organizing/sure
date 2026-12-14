/**
 * The entries of a drop-down list (e.g. countries) as the client sees them: the
 * first entry stays first (Switzerland), the others alphabetically in the language
 * of the questionnaire, as AHS asks for in the codebook.
 *
 * The lists are stored in the same order in every language, so an entry's position
 * says which entry it is in the other languages; only the display is sorted, the
 * stored lists and the answers (the entry's text) stay as they are.
 */
export function sortChoices(choices: readonly string[], language: string | null): string[] {
  if (choices.length <= 2) return [...choices]
  const collator = new Intl.Collator(language || undefined, { sensitivity: 'base' })
  const [first, ...rest] = choices
  return [first!, ...rest.sort(collator.compare)]
}
