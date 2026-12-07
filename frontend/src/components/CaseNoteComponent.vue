<script setup lang="ts">
import { useCase } from '@/composables/useCase'
import { useTexts } from '@/composables/useTexts'
import { formatDate } from '@vueuse/core'
import MarkdownIt from 'markdown-it'
import { Textarea } from 'primevue'
import { computed, ref } from 'vue'

const md = new MarkdownIt({
  linkify: true,
  html: true,
  breaks: true,
  typographer: true,
})

// Locked while the client cannot see results at all, a note would never reach them.
defineProps<{ locked?: boolean }>()

const { visit, notes, createCaseNote, setCaseNoteHidden } = useCase()
const isHospitalMode = computed(() => Boolean(visit.value?.hospital_mode))
const text = ref('')

const { getText: t } = useTexts()
function onCreate() {
  createCaseNote(text.value)
  text.value = ''
}
</script>

<template>
  <Panel :header="t('case-notes').value" toggleable collapsed>
    <section v-for="note in notes" :key="note.id!" class="note">
      <div>
        <p v-html="md.renderInline(note.note)"></p>
        <p class="small">
          {{ formatDate(new Date(note.created_at), 'YYYY-MM-DD HH:mm') }} -
          {{ note.user.first_name }} {{ note.user.last_name }} ({{ note.user.tenant }})
        </p>
      </div>
      <div class="actions" v-if="!isHospitalMode">
        <ToggleSwitch
          :model-value="!note.hidden"
          :disabled="locked"
          @update:model-value="(value: boolean) => setCaseNoteHidden(note.id!, !value)"
        />
        <label>{{ !note.hidden ? t('visible') : t('hidden') }}</label>
      </div>
    </section>
    <Message severity="warn" variant="simple" size="small" v-if="locked">
      {{
        t(
          'client-communication-locked',
          'The results have to be communicated by phone. The client does not see notes or documents, so nothing can be added.',
        )
      }}
    </Message>
    <div class="form-row" v-if="!locked">
      <div class="field">
        <Textarea
          v-model="text"
          :placeholder="t('add-note-placeholder').value"
          rows="5"
          cols="33"
          :auto-resize="true"
        />
        <Message severity="info" variant="simple" size="small">
          {{
            isHospitalMode
              ? t(
                  'hospital-mode-internal-only',
                  'Hospital mode: notes and documents are internal only and are never visible to clients.',
                )
              : t('case-note-info')
          }}
        </Message>
      </div>
      <Button
        class="button"
        :label="t('add-note').value"
        @click="onCreate"
        :disabled="text.length == 0"
      />
    </div>
  </Panel>
</template>

<style scoped>
.form-row {
  display: flex;
  flex-direction: column;
  gap: 1rem;
  margin-top: 1rem;
}
.form-row .field {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.button {
  align-self: flex-end;
}

.note {
  border-bottom: 1px solid var(--color-ahs-light-gray);
  padding: 0.8rem;
  margin-bottom: 0.5rem;
  display: flex;
  flex-direction: row;
  justify-content: space-between;
  align-items: stretch;
}
.note div {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.note p {
  margin: 0;
}

.actions {
  display: flex;
  gap: 0.5rem;
  flex-direction: column;
}
.small {
  font-size: 0.8rem;
  color: var(--color-ahs-dark-gray);
  margin-top: 0.3rem;
}
</style>
