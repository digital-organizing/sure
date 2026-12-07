<script setup lang="ts">
import { useTexts } from '@/composables/useTexts'

const { getText: t, render: r } = useTexts()
</script>

<template>
  <Panel class="hospital-privacy-notice">
    <template #header>
      <h4>{{ t('hospital-privacy-header') }}</h4>
    </template>
    <p class="hospital-privacy-text" v-html="r('hospital-privacy-text')"></p>
  </Panel>
</template>

<style scoped>
.hospital-privacy-notice {
  margin-top: 1.5rem;
}

h4 {
  margin: 0;
}

.hospital-privacy-text {
  margin: 0;
  font-size: 1rem;
  line-height: 1.4;
  color: var(--color-ahs-gray-700);
}
</style>
