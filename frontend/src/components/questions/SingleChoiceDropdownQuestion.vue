<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RadioButton, Select } from 'primevue'
import {
  type ClientAnswerSchema,
  type ClientQuestionSchema,
  type ConsultantAnswerSchema,
  type ConsultantQuestionSchema,
} from '@/client'
import { useQuestionAnswer } from '@/composables/useQuestionAnswer'
import type { ComputedRef } from 'vue'
import { useTexts } from '@/composables/useTexts'
import { sortChoices } from '@/composables/sortChoices'

const props = defineProps<{
  question: ClientQuestionSchema | ConsultantQuestionSchema
  remote?: ComputedRef<ClientAnswerSchema | ConsultantAnswerSchema | null>
  consultant?: boolean
}>()

const { answer, updateAnswer } = useQuestionAnswer(props.question, props.remote, props.consultant)
const { getText: t, language } = useTexts()

// Switzerland first, the others alphabetically in the language of the questionnaire
const sortedChoices = computed<Record<string, string[]>>(() =>
  Object.fromEntries(
    (props.question.options ?? []).map((option) => [
      option.code,
      sortChoices((option.choices as string[] | null | undefined) ?? [], language.value),
    ]),
  ),
)

// The option picked with the radio buttons. Kept apart from the answer, because an
// option with a drop-down is only an answer once an entry of the drop-down is chosen;
// until then its text is the placeholder ("Please select:"), which must not be stored.
const picked = ref<string | null>(answer.value.choices[0]?.code || null)
watch(
  () => answer.value.choices[0]?.code,
  (code) => {
    if (code) picked.value = code
  },
)

function storeAnswer(code: string | null, selections: Record<string, string>) {
  const option = code === null ? undefined : props.question.options?.find((opt) => opt.code == code)
  if (!option || code === null) {
    updateAnswer([], [])
    return
  }
  if (option.choices && option.choices.length > 0) {
    const selection = selections[code]
    if (selection) {
      updateAnswer([code], [selection])
    } else {
      updateAnswer([], [])
    }
    return
  }
  updateAnswer([code], [option.text || ''])
}

const selectedChoice = computed<string | null>({
  get() {
    return picked.value
  },
  set(newChoice: string | null) {
    picked.value = newChoice
    storeAnswer(newChoice, dropdownSelections.value)
  },
})
const dropdownSelections = computed<Record<string, string>>({
  get() {
    const selections: Record<string, string> = {}
    if (answer.value.choices && answer.value.choices.length > 0) {
      const selectedCode = answer.value.choices[0]!.code
      const selectedText = answer.value.choices[0]!.text
      const selectedOption = props.question.options?.find((opt) => opt.code === selectedCode)

      // Only return dropdown selection if it differs from the default option text
      if (selectedOption?.choices && selectedText !== selectedOption.text) {
        selections[selectedCode] = selectedText
      }
    }
    return selections
  },
  set(newSelections: Record<string, string>) {
    if (picked.value !== null) {
      storeAnswer(picked.value, newSelections)
    }
  },
})

function triggerDropdownUpdate() {
  // Trigger the computed setters to update the answer
  dropdownSelections.value = dropdownSelections.value
}

function getAnswer() {
  return answer.value
}

if (props.question.options.length === 1 && picked.value === null) {
  // Preselect the only available option, which shows its drop-down. Nothing is
  // stored until an entry of the drop-down is chosen.
  picked.value = props.question.options[0]!.code || null
}
defineExpose({
  getAnswer,
})
</script>

<template>
  <div class="single-choice-dropdown-question">
    <div
      v-for="option in question.options"
      :key="option.code || 0"
      class="client-option-item"
      :class="{
        'with-text-input': option.choices && option.choices.length > 0,
        active: selectedChoice === option.code,
      }"
    >
      <RadioButton
        v-model="selectedChoice"
        :value="option.code"
        :inputId="`option-${option.code}`"
        :name="`question-${question.id}`"
        v-if="question.options.length > 1"
      />
      <label
        :for="`option-${option.code}`"
        class="client-option-label"
        v-if="question.options.length > 1"
      >
        {{ option.text }}
      </label>
      <Select
        v-if="option.choices && option.choices.length && selectedChoice === option.code"
        v-model="dropdownSelections[option.code!]"
        @change="triggerDropdownUpdate"
        filter
        :options="sortedChoices[option.code!]"
        :placeholder="t('client-question-select-option-placeholder').value"
        class="dropdown-select"
        :class="{ only: question.options.length <= 1 }"
      />
    </div>
  </div>
</template>
