<script setup lang="ts">
import { ref, computed, type ComputedRef } from 'vue'
import { type AnswerSchema, type ClientAnswerSchema, type ClientQuestionSchema } from '@/client'
import { Form } from '@primevue/forms'
import SingleChoiceQuestion from './questions/SingleChoiceQuestion.vue'
import MultipleChoiceQuestion from './questions/MultipleChoiceQuestion.vue'
import OpenTextQuestion from './questions/OpenTextQuestion.vue'
import SingleChoiceTextQuestion from './questions/SingleChoiceTextQuestion.vue'
import MultipleChoiceTextQuestion from './questions/MultipleChoiceTextQuestion.vue'
import SingleChoiceDropdownQuestion from './questions/SingleChoiceDropdownQuestion.vue'
import MultiChoiceMultiTextQuestion from './questions/MultiChoiceMultiTextQuestion.vue'

const props = defineProps<{
  question: ClientQuestionSchema
  remote?: ComputedRef<ClientAnswerSchema | null>
  hideTitle: boolean
}>()

const questionComponentRef = ref<{ getAnswer: () => AnswerSchema } | null>(null)

// Determine which component to use based on question format and options
const questionComponent = computed(() => {
  const format = props.question.format
  const hasDropdowns = props.question.options?.some(
    (option) => option.choices && option.choices.length > 0,
  )

  switch (format) {
    case 'single choice':
      return hasDropdowns ? SingleChoiceDropdownQuestion : SingleChoiceQuestion
    case 'multiple choice':
      return MultipleChoiceQuestion
    case 'single choice + open text field':
      return SingleChoiceTextQuestion
    case 'multiple choice + open text field':
      return MultipleChoiceTextQuestion
    case 'open text field':
    case 'long text field':
      return OpenTextQuestion
    case 'multiple choice + multiple open text field':
      return MultiChoiceMultiTextQuestion
    default:
      console.warn(`Unknown question format: ${format}, defaulting to SingleChoiceQuestion.`)
      return SingleChoiceQuestion
  }
})

function getClientAnswer(): AnswerSchema {
  if (questionComponentRef.value?.getAnswer) {
    return questionComponentRef.value.getAnswer()
  }

  // Fallback
  return {
    choices: [],
    questionId: props.question.id!,
  }
}

defineExpose({
  getClientAnswer,
})
</script>

<template>
  <Form class="client-question">
    <div class="question-content">
      <p class="question-text" v-if="!hideTitle">{{ question.question_text }}</p>
      <component :is="questionComponent" ref="questionComponentRef" :question="question" />
    </div>
  </Form>
</template>

<style scoped>
.question-content {
  margin-bottom: 1rem;
  margin-top: 0.5rem;
}

.question-text {
  color: var(--color-ahs-black);
  font-family: 'Circular Std';
  font-size: 18px;
  font-style: normal;
  font-weight: 700;
  line-height: 22px; /* 111.111% */
  margin-bottom: 10px;
  margin-top: 12.5px;
}
</style>
