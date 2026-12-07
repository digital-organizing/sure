<script setup lang="ts">
import { tenantsApiGetDoneInstructions, tenantsApiGetLocationById } from '@/client'
import ClientLogoFooter from '@/components/ClientLogoFooter.vue'
import ClientLogoHeader from '@/components/ClientLogoHeader.vue'
import PrivacyPanel from '@/components/PrivacyPanel.vue'
import { useTexts } from '@/composables/useTexts'
import { onMounted, ref } from 'vue'
import { useAdvertisement } from '@/composables/useAdvertisements'
import { useRender } from '@/composables/useRender'

const props = defineProps<{
  caseId: string
  showCaseId: boolean
}>()

const { getText: t, formatText: f, language, onLanguageChange } = useTexts()
const { showAdvertisements, fetchAdvertisements } = useAdvertisement()
const { renderMarkdown } = useRender()
const hospitalMode = ref(false)
const doneInstructions = ref<string | null>(null)

async function fetchDoneInstructions() {
  const response = await tenantsApiGetDoneInstructions({
    path: { case_id: props.caseId },
    query: { lang: language.value },
  })
  doneInstructions.value = response.data?.done_instructions?.trim()
    ? response.data.done_instructions
    : null
}

fetchAdvertisements(props.caseId)
fetchDoneInstructions()

onLanguageChange(() => {
  fetchAdvertisements(props.caseId)
  fetchDoneInstructions()
})

onMounted(() => {
  tenantsApiGetLocationById({ path: { case_id: props.caseId } }).then((response) => {
    hospitalMode.value = Boolean(response.data?.hospital_mode)
  })
  setTimeout(() => {
    scrollTo({ top: 0, behavior: 'smooth' })
  }, 100)
})
</script>

<template>
  <div class="client-form-view">
    <div>
      <ClientLogoHeader :case-id="props.caseId" />
    </div>
    <div class="client-section-element" id="client-done-flex">
      <h1 class="client-h1" style="margin: 0">
        {{ t('client-done-title') }}
      </h1>
      <template v-if="hospitalMode">
        <div
          class="client-body"
          style="margin: 0"
          v-html="
            f('client-done-hospital-message', [{ key: 'case_id', value: props.caseId }], true).value
          "
        />
        <div
          v-if="doneInstructions"
          class="client-body"
          style="margin: 0"
          v-html="renderMarkdown(doneInstructions)"
        />
        <PrivacyPanel />
      </template>
      <template v-else>
        <template v-if="showCaseId">
          <p class="client-body" style="margin: 0">
            {{ t('client-done-note') }}
          </p>
          <p id="client-done-caseid" style="margin: 0">
            {{ props.caseId }}
          </p>
        </template>
        <div
          v-if="doneInstructions"
          class="client-body"
          style="margin: 0"
          v-html="renderMarkdown(doneInstructions)"
        />
      </template>
    </div>
    <Message
      class="client-done-advertisement"
      variant="outlined"
      v-for="advertisement in showAdvertisements"
      :key="advertisement.id!"
    >
      <div v-html="renderMarkdown(advertisement.content)" />
    </Message>
    <div id="client-welcome-ahs-logo-footer">
      <ClientLogoFooter />
    </div>
  </div>
</template>

<style scoped>
.client-form-view {
  display: flex;
  min-height: 100vh;
  flex-direction: column;
}

#client-done-flex {
  display: flex;
  padding-top: 30px;
  padding-bottom: 30px;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  gap: 20px;
  margin-top: 75px;
}

#client-done-caseid {
  text-align: center;
  font-size: 28px;
  font-style: normal;
  font-weight: 700;
  line-height: 24.5px;
}

#client-welcome-ahs-logo-footer {
  margin-top: auto;
}

.client-done-advertisement {
  margin: 0 5% 0 5%;
}
</style>
