<script setup lang="ts">
import type { QuestionnaireSchema } from '@/client'
import ClientBottomNavButtons from './ClientBottomNavButtons.vue'
import HospitalPrivacyNotice from './HospitalPrivacyNotice.vue'

import ClientRecapSection from './ClientRecapSection.vue'

const props = defineProps<{
  hasNext: boolean
  hasPrevious: boolean
  form: QuestionnaireSchema
  formIndex: number
  hospitalMode?: boolean
}>()

const emits = defineEmits<{
  (_e: 'next'): void
  (_e: 'previous'): void
  (_e: 'submit'): void
  (_e: 'edit-section', _index: number): void
}>()

// const answersStore = userAnswersStore()
</script>

<template>
  <div class="client-section-element">
    <div>
      <ClientRecapSection
        v-for="(section, index) in props.form.sections"
        :key="section.id ?? index"
        :section="section"
        :section-index="index"
        @edit-section="(targetIndex) => emits('edit-section', targetIndex)"
      />
    </div>
    <HospitalPrivacyNotice v-if="props.hospitalMode && !props.hasNext" />
    <div class="client-bottom-button-section">
      <ClientBottomNavButtons
        @next="emits('next')"
        @previous="emits('previous')"
        @submit="emits('submit')"
        :section="props.form.sections[props.formIndex]!"
        :has-next="props.hasNext"
        :has-previous="props.hasPrevious"
      />
    </div>
  </div>
</template>
