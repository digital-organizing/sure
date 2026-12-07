<script lang="ts" setup>
import { sureApiGetDocumentLink } from '@/client'
import { useCase } from '@/composables/useCase'
import { useTexts } from '@/composables/useTexts'
import { formatDate } from '@vueuse/core'
import { computed, ref } from 'vue'

// Locked while the client cannot see results at all, a document would never
// reach them. Existing documents stay readable, e.g. the lab report.
defineProps<{ locked?: boolean }>()

const { documents, uploadDocument, setDocumentHidden, visit, error } = useCase()
const isHospitalMode = computed(() => Boolean(visit.value?.hospital_mode))
const { getText: t } = useTexts()

const fileName = ref('')
const fileupload = ref()
const hasFile = ref(false)

async function onUpload(event: unknown) {
  const file = (event as { files: File[] }).files[0]!
  await uploadDocument(file, fileName.value)
  fileName.value = ''
  fileupload.value.clear()
}

async function triggerUpload() {
  fileupload.value.upload()
}

async function downloadDocument(id: number) {
  const link = await sureApiGetDocumentLink({
    path: { doc_pk: id, pk: visit.value!.case },
    body: { key: '' },
  })
  if (link.data) {
    window.open(link.data.link, '_blank')
  }
}

function onSelect(event: unknown) {
  hasFile.value = true
  if (fileName.value.length === 0) {
    const file = (event as { files: File[] }).files[0]
    if (!file) return
    fileName.value = file.name
  }
}
</script>

<template>
  <Panel
    :header="
      documents.length ? `${t('documents').value} (${documents.length})` : t('documents').value
    "
    toggleable
    collapsed
  >
    <div v-for="document in documents" :key="document.id!" class="document">
      <div class="info">
        <span class="link" @click="downloadDocument(document.id!)">
          {{ document.name }}
        </span>
        <span class="small"
          >{{ formatDate(new Date(document.uploaded_at), 'YYYY-MM-DD HH:mm') }}
          <template v-if="document.user">
            - {{ document.user.first_name }} {{ document.user.last_name }} ({{
              document.user.tenant
            }})
          </template>
        </span>
      </div>
      <div class="actions" v-if="!isHospitalMode">
        <label :for="'toggle_' + document.id!">{{
          document.hidden ? t('hidden') : t('visible')
        }}</label>
        <ToggleSwitch
          :input-id="'toggle_' + document.id!"
          :label="document.hidden ? t('hidden').value : t('visible').value"
          :model-value="!document.hidden"
          :disabled="locked"
          @update:model-value="(value: boolean) => setDocumentHidden(document.id!, !value)"
        />
      </div>
    </div>

    <Message severity="warn" variant="simple" size="small" v-if="locked">
      {{
        t(
          'client-communication-locked',
          'The results have to be communicated by phone. The client does not see notes or documents, so nothing can be added.',
        )
      }}
    </Message>
    <div class="upload-row" v-if="!locked">
      <div class="input-row">
        <InputText v-model="fileName" :placeholder="t('give-file-name').value" />
        <FileUpload
          ref="fileupload"
          mode="basic"
          name="demo[]"
          @select="onSelect"
          @remove="hasFile = false"
          :custom-upload="true"
          :show-cancel-button="true"
          @uploader="onUpload"
        />
      </div>

      <Button
        :label="t('upload').value"
        @click="triggerUpload"
        :disabled="fileName.length == 0 || !hasFile"
      />
    </div>
    <Message severity="error" v-if="error" size="small" variant="simple">
      {{ error }}
    </Message>
    <Message severity="info" variant="simple" size="small" v-if="!locked">
      {{
        isHospitalMode
          ? t(
              'hospital-mode-internal-only',
              'Hospital mode: notes and documents are internal only and are never visible to clients.',
            )
          : t('document-upload-info')
      }}
    </Message>
  </Panel>
</template>

<style scoped>
.document {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 0.5rem;
  margin-bottom: 0.5rem;
}
.upload-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 1rem;
  justify-content: space-between;
  margin-bottom: 0.3rem;
}
.input-row {
  display: flex;
  align-items: center;
  gap: 0.5rem;
}
.actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.5rem;
}

.link {
  text-decoration: underline;
  font-weight: bold;
  color: var(--text-color);
  cursor: pointer;
  margin-bottom: 0.3rem;
}

.small {
  font-size: 0.8rem;
  color: var(--color-ahs-dark-gray);
}

.info {
  display: flex;
  flex-direction: column;
}

.p-message {
  margin-top: 0.6rem;
}
</style>
