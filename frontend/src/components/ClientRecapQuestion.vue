<script setup lang="ts">
import { computed } from 'vue'
import { type ClientQuestionSchema } from '@/client'
import { userAnswersStore } from '@/stores/answers'
import { useTexts } from '@/composables/useTexts'

const props = defineProps<{
  question: ClientQuestionSchema
}>()

const answersStore = userAnswersStore()
const { getText: t } = useTexts()

const answer = computed(() => {
  const id = props.question.id
  return id != null ? answersStore.getAnswerForQuestion(id) : null
})

const selectedChoiceText = computed(() => {
  const choices = answer.value?.choices
  return choices && choices.length > 0 ? choices.map((choice) => choice.text).join(', ') : ''
})
</script>

<template>
  <div class="client-recap-question">
    <div class="client-recap-question-text">
      {{ question.question_text }}
    </div>
    <div class="client-recap-question-answer">
      {{ selectedChoiceText || t('client-recap-no-answer') }}
    </div>
  </div>
</template>

<style scoped>
.client-recap-question {
  padding-bottom: 8px;
}
.client-recap-question-text {
  color: var(--color-ahs-black);
  font-family: 'Circular Std';
  font-size: 15px;
  font-style: normal;
  font-weight: 450;
  line-height: 20px; /* 133.333% */
}
.client-recap-question-answer {
  color: var(--color-ahs-black);
  font-family: 'Circular Std';
  font-size: 15px;
  font-style: normal;
  font-weight: 700;
  line-height: 20px; /* 133.333% */
}
</style>
