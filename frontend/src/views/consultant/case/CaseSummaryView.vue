<script setup lang="ts">
import { type ClientQuestionSchema, type ConsultantQuestionSchema, type TestSchema } from '@/client'
import ConsultantSection from '@/components/ConsultantSection.vue'
import ReportFormsComponent from '@/components/ReportFormsComponent.vue'
import { useCase } from '@/composables/useCase'
import { useTexts } from '@/composables/useTexts'
import { userAnswersStore } from '@/stores/answers'
import { useClipboard } from '@vueuse/core'
import { useToast } from 'primevue'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

defineProps<{
  caseId: string
}>()

const router = useRouter()
const { getText: t } = useTexts()
const {
  mapAnswersForClientQuestion,
  mapAnswersForConsultantQuestion,
  selectedTests,
  freeFormTests,
  clientAnswers,
  visit,
  consultantQuestionnaire,
} = useCase()

const showClient = ref(false)
const showConsultant = ref(true)

const { copy } = useClipboard()
const toast = useToast()

const answerStore = userAnswersStore()

const selectedTestKinds = computed(() => {
  return selectedTests.value.map((test) => {
    return {
      testKind: test.test_kind,
      test,
    }
  })
})

function optionForTest(test: TestSchema) {
  const latest = test.results.sort((a, b) => b.created_at.localeCompare(a.created_at)).at(0)
  if (!latest) {
    return null
  }
  const option = test.test_kind.result_options.find((option) => option.id == latest.result_option)
  return option
}

function getLine(q: ClientQuestionSchema | ConsultantQuestionSchema, kind = 'client'): string {
  const label = q.label || q.question_text
  const answers =
    'client' == kind ? mapAnswersForClientQuestion(q.id!) : mapAnswersForConsultantQuestion(q.id!)
  return `${label}: ` + answers.map((a) => a.text).join(', ')
}

function copyAnswersToClipboard() {
  let text = ''
  for (const section of answerStore.schema?.sections || []) {
    for (const question of section.client_questions) {
      if (!question.copy_paste) continue
      text += getLine(question, 'client') + '\n'
    }
  }

  for (const question of consultantQuestionnaire?.value?.consultant_questions || []) {
    if (!question.copy_paste) continue
    text += getLine(question, 'consultant') + '\n'
  }

  copy(text).then(() => {
    toast.add({
      severity: 'success',
      summary: t('copied-to-clipboard').value,
      detail: t('answers-copied-to-clipboard').value,
      life: 3000,
    })
  })
}

function copyTestsToClipboard() {
  let text = ''
  for (const test of selectedTestKinds.value) {
    text += `${test.testKind.name}: ${optionForTest(test.test)?.label || 'no result'}\n`
  }
  for (const test of freeFormTests.value) {
    text += `${test.name}: ${test.result || 'no result'}\n`
  }

  copy(text).then(() => {
    toast.add({
      severity: 'success',
      summary: t('copied-to-clipboard').value,
      detail: t('tests-copied-to-clipboard').value,
      life: 3000,
    })
  })
}

function onBack() {
  router.push({ name: 'consultant-tests', params: { caseId: visit.value?.case } })
}

function onNext() {
  router.push({ name: 'consultant-results', params: { caseId: visit.value?.case } })
}
</script>
<template>
  <section v-if="answerStore.schema && clientAnswers !== null">
    <header class="case">
      <h2>{{ t('client-questionnaire-title').value }}</h2>
      <Button
        :icon="showClient ? 'pi pi-eye-slash' : 'pi pi-eye'"
        size="small"
        severity="secondary"
        @click="showClient = !showClient"
        :title="t('expand-client-sections').value"
      />
    </header>
    <template v-if="showClient">
      <div v-for="section in answerStore.schema.sections" :key="section.id!" class="section">
        <ConsultantSection :section="section" :disable-edit="true" />
      </div>
    </template>

    <header>
      <h2>{{ t('consultant-title') }}</h2>
      <Button
        :icon="showConsultant ? 'pi pi-eye-slash' : 'pi pi-eye'"
        size="small"
        severity="secondary"
        @click="showConsultant = !showConsultant"
        :title="t('expand-consultant-questions').value"
      />
    </header>
    <section v-if="showConsultant">
      <div
        v-for="question in consultantQuestionnaire?.consultant_questions"
        :key="question.id!"
        class="consultation-question"
      >
        <h3>{{ question.label || question.question_text }}</h3>
        <div v-for="answer in mapAnswersForConsultantQuestion(question.id!)" :key="answer.id">
          {{ answer.text }}
        </div>
      </div>
      <div class="tags-wrapper">
        <h3>{{ t('tags').value }}</h3>
        <div class="tags">
          <Tag v-for="tag in visit?.tags || []" :key="tag" :value="tag" severity="secondary" />
        </div>
      </div>
      <Button
        class="copy-btn"
        icon="pi pi-copy"
        :label="t('copy-to-clipboard').value"
        severity="primary"
        @click="copyAnswersToClipboard"
      />
    </section>

    <section>
      <h3>{{ t('selected-tests').value }}</h3>
      <div v-for="test in selectedTestKinds" :key="test.testKind.id!" class="selected-test">
        <span>
          {{ test.testKind.name }}
        </span>
        <span
          class="test-result"
          :style="'--test-color: ' + (optionForTest(test.test)?.color || '#aaa')"
        >
          {{ optionForTest(test.test)?.label || 'no result' }}
        </span>
      </div>
      <div v-for="test in freeFormTests" :key="test.id!" class="selected-test">
        <span>
          {{ test.name }}
        </span>
        <span class="test-result" :style="'--test-color: #aaa'">
          {{ test.result || 'no result' }}
        </span>
      </div>

      <Button
        class="copy-btn"
        icon="pi pi-copy"
        :label="t('copy-to-clipboard').value"
        severity="primary"
        @click="copyTestsToClipboard"
      />
    </section>

    <ReportFormsComponent v-if="visit?.hospital_mode" :caseId="caseId" />
  </section>
  <footer class="case-footer">
    <Button :label="t('back').value" severity="secondary" @click="onBack()" />
    <Button :label="t('next').value" severity="primary" @click="onNext()" />
  </footer>
</template>

<style scoped>
.section {
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}

header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 0;
}
h3 {
  margin-bottom: 0.3rem;
  margin-top: 0.9rem;
}
.tags-wrapper {
  display: flex;
  align-items: center;
  gap: 1rem;
  margin-top: 0.8rem;
  margin-bottom: 0.8rem;
}
.tags-wrapper h3 {
  margin: 0;
}
.tags {
  display: flex;
  gap: 0.5rem;
}
section {
  margin-bottom: 1rem;
}
.selected-test {
  margin-bottom: 0.5rem;
  display: flex;
  justify-content: space-between;
}
.test-result {
  font-weight: bold;
  background-color: var(--test-color);
  padding: 0.2rem 0.5rem;
  border-radius: 0.3rem;
  color: white;
}
.copy-btn {
  margin-top: 0.8rem;
  margin-bottom: 1.3rem;
}
</style>
