<script setup lang="ts">
import { useTexts } from '@/composables/useTexts'

const { getText: t, render: r } = useTexts()
</script>

<template>
  <Panel :toggleable="true" :collapsed="true" class="privacy-panel">
    <template #header>
      <h4>{{ t('privacy-header') }}</h4>
    </template>
    <div class="privacy-body">
      <p v-html="r('client-phone-privacy')" class="health-info-text"></p>
      <br />
      <p v-html="r('client-phone-improving-health')" class="health-info-text"></p>
    </div>
  </Panel>
</template>

<style scoped>
.privacy-panel {
  width: 100%;
  margin-bottom: 1rem;
}

.privacy-body {
  margin-bottom: 1rem;
}

p {
  margin: 0;
}

.health-info-text {
  font-size: 1rem;
  line-height: 1.2;
  color: var(--color-ahs-gray-700);
}

.health-info-text:first-of-type {
  margin-top: 1rem;
}

.health-info-text:last-of-type {
  margin-bottom: 1rem;
}
</style>
