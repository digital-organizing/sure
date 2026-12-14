import { describe, expect, it } from 'vitest'
import { sortChoices } from '@/composables/sortChoices'

describe('sortChoices', () => {
  it('keeps the first entry and sorts the others in the language', () => {
    // Stored in the order of the English names
    const german = ['Schweiz', 'Österreich', 'Frankreich', 'Deutschland', 'Italien', 'Ägypten']
    expect(sortChoices(german, 'de')).toEqual([
      'Schweiz',
      'Ägypten',
      'Deutschland',
      'Frankreich',
      'Italien',
      'Österreich',
    ])
  })

  it('sorts accents as their letter', () => {
    expect(sortChoices(['Suisse', 'Égypte', 'Allemagne', 'États-Unis'], 'fr')).toEqual([
      'Suisse',
      'Allemagne',
      'Égypte',
      'États-Unis',
    ])
  })

  it('leaves the stored list unchanged', () => {
    const stored = ['Switzerland', 'Germany', 'Austria']
    sortChoices(stored, 'en')
    expect(stored).toEqual(['Switzerland', 'Germany', 'Austria'])
  })

  it('works without a language', () => {
    expect(sortChoices(['Switzerland', 'Germany', 'Austria'], null)).toEqual([
      'Switzerland',
      'Austria',
      'Germany',
    ])
  })
})
