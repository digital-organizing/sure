import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import type { ClientQuestionSchema, QuestionnaireSchema } from '@/client'
import { userAnswersStore } from '@/stores/answers'

function question(
  id: number,
  code: string,
  extra: Partial<ClientQuestionSchema> = {},
): ClientQuestionSchema {
  return {
    id,
    code,
    question_text: code,
    format: 'single choice',
    show_for_options: [],
    conditions: [],
    options: [],
    ...extra,
  } as ClientQuestionSchema
}

const birthCountry = question(1, 'BIRTHCOUNTRY', {
  options: [{ id: 11, code: '1', text: 'Please select:', choices: ['Switzerland', 'Germany'] }],
})
const residenceCountry = question(2, 'RESIDENCECOUNTRY', {
  options: [{ id: 21, code: '1', text: 'Please select:', choices: ['Switzerland', 'Germany'] }],
})
const hivStatus = question(3, 'HIVSTATUS', {
  options: [
    { id: 31, code: '1', text: 'Yes' },
    { id: 32, code: '0', text: 'No' },
  ],
})
// Shown for BIRTHCOUNTRY ≠ Switzerland AND RESIDENCECOUNTRY = Switzerland
const immigrationYear = question(4, 'IMMIGRATIONYEAR', {
  conditions: [
    { depends_on: 1, negate: true, option_codes: [], entries: ['Schweiz', 'Switzerland'] },
    { depends_on: 2, negate: false, option_codes: [], entries: ['Schweiz', 'Switzerland'] },
  ],
})
const treatment = question(5, 'HIVPOS_TREATMENT', { show_for_options: [31] })
// HIV negative → protection → PrEP → questions on PrEP
const protection = question(6, 'HIVNEG_PROTECTION', {
  show_for_options: [32],
  options: [
    { id: 61, code: '1', text: 'PrEP' },
    { id: 62, code: '2', text: 'Condoms' },
  ],
})
const prepSideEffects = question(7, 'PREP_SIDEEFFECTS', {
  show_for_options: [61],
  options: [{ id: 71, code: '1', text: 'Yes' }],
})

describe('isQuestionVisible', () => {
  let store: ReturnType<typeof userAnswersStore>

  beforeEach(() => {
    setActivePinia(createPinia())
    store = userAnswersStore()
    store.setSchema({
      name: 'VCT 2027',
      sections: [
        {
          title: 'About you',
          client_questions: [
            birthCountry,
            residenceCountry,
            hivStatus,
            immigrationYear,
            treatment,
            protection,
            prepSideEffects,
          ],
        },
      ],
    } as QuestionnaireSchema)
  })

  const answer = (questionId: number, code: string, text: string) =>
    store.setAnswerForQuestion(questionId, [{ code, text }])

  it('shows a question without conditions', () => {
    expect(store.isQuestionVisible(hivStatus)).toBe(true)
  })

  it('hides a combined condition until both questions are answered', () => {
    expect(store.isQuestionVisible(immigrationYear)).toBe(false)
    answer(1, '1', 'Germany')
    expect(store.isQuestionVisible(immigrationYear)).toBe(false)
  })

  it('shows when all conditions hold, in any language', () => {
    answer(1, '1', 'Deutschland')
    answer(2, '1', 'Schweiz')
    expect(store.isQuestionVisible(immigrationYear)).toBe(true)
  })

  it('hides when one condition fails', () => {
    answer(1, '1', 'Switzerland')
    answer(2, '1', 'Switzerland')
    expect(store.isQuestionVisible(immigrationYear)).toBe(false)
  })

  it('keeps the options a question is shown for', () => {
    expect(store.isQuestionVisible(treatment)).toBe(false)
    answer(3, '1', 'Yes')
    expect(store.isQuestionVisible(treatment)).toBe(true)
    answer(3, '0', 'No')
    expect(store.isQuestionVisible(treatment)).toBe(false)
  })

  it('removes the answers of questions a changed answer hides, along the whole chain', () => {
    answer(3, '0', 'No')
    answer(6, '1', 'PrEP')
    answer(7, '1', 'Yes')
    expect(store.isQuestionVisible(prepSideEffects)).toBe(true)

    answer(3, '1', 'Yes')

    expect(store.isQuestionVisible(protection)).toBe(false)
    expect(store.isQuestionVisible(prepSideEffects)).toBe(false)
    expect(store.getAnswerForQuestion(6)).toBeNull()
    expect(store.getAnswerForQuestion(7)).toBeNull()
    expect(store.getAnswerForQuestion(3)).not.toBeNull()
  })

  it('keeps the answers of questions that stay visible', () => {
    answer(1, '1', 'Germany')
    answer(2, '1', 'Switzerland')
    answer(4, '1', '2019')
    answer(3, '0', 'No')

    expect(store.getAnswerForQuestion(4)).not.toBeNull()

    answer(1, '1', 'Switzerland')
    expect(store.getAnswerForQuestion(4)).toBeNull()
    expect(store.getAnswerForQuestion(1)).not.toBeNull()
  })
})
