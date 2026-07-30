<template>
  <div style="margin-bottom: 2rem;">
    <input
      type="file"
      ref="fileInputRef"
      style="display: none;"
      multiple
      accept=".pdf"
      @change="handleFileSelect"
    />
    <div
      :class="['upload-dropzone', isDragging ? 'dragging' : '']"
      @dragover.prevent="isDragging = true"
      @dragleave.prevent="isDragging = false"
      @drop.prevent="handleDrop"
      @click="triggerFileSelect"
    >
      <div className="upload-icon">
        <Upload :size="24" />
      </div>
      <div>
        <p style="font-weight: 600; font-size: 1rem; color: #fff; margin-bottom: 0.25rem;">
          {{ jobId ? 'Drag & Drop Candidate CVs' : 'AI Auto-Match: Drag & Drop CVs' }}
        </p>
        <p>{{ jobId ? 'or click to browse local files (PDF only)' : 'or click to upload and match CVs across all active jobs' }}</p>
      </div>
      <span style="color: var(--text-muted);">You can upload multiple CVs at once</span>
    </div>

    <div v-if="queue.length > 0" className="glass-card" style="padding: 1.25rem; margin-top: 1.5rem;">
      <div
        style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 1rem;"
      >
        <h3 style="font-size: 1.05rem; font-weight: 600;">Screening Queue</h3>
        <button
          v-if="hasFinishedItems && !isProcessing"
          type="button"
          className="btn btn-secondary"
          style="padding: 0.35rem 0.75rem; font-size: 0.8rem;"
          @click="clearCompleted"
        >
          Clear Results
        </button>
      </div>

      <div className="upload-queue">
        <div
          v-for="item in queue"
          :key="item.id"
          className="queue-item"
          :style="{
            borderColor:
              item.status === 'success'
                ? 'rgba(16, 185, 129, 0.2)'
                : item.status === 'error'
                ? 'rgba(239, 68, 68, 0.2)'
                : 'var(--border-color)',
          }"
        >
          <div className="queue-item-info">
            <FileText :size="18" style="color: var(--primary);" />
            <span className="queue-item-name">{{ item.file.name }}</span>
          </div>

          <div className="queue-item-status">
            <template v-if="item.status !== 'success' && item.status !== 'error'">
              <div className="spinner"></div>
              <span>{{ getStatusText(item.status) }}</span>
            </template>

            <template v-if="item.status === 'success'">
              <span className="text-success" style="display: flex; align-items: center; gap: 0.3rem;">
                <CheckCircle :size="16" />
                Done
              </span>
            </template>

            <template v-if="item.status === 'error'">
              <span
                className="text-danger"
                style="display: flex; align-items: center; gap: 0.3rem;"
                :title="item.errorMsg"
              >
                <AlertTriangle :size="16" />
                Error: {{ item.errorMsg || 'Failed' }}
              </span>
            </template>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue';
import { Upload, FileText, CheckCircle, AlertTriangle } from '@lucide/vue';

const props = defineProps({
  jobId: {
    type: String,
    required: false,
    default: null,
  },
});

const emit = defineEmits(['upload-success']);

const isDragging = ref(false);
const queue = ref([]);
const isProcessing = ref(false);
const fileInputRef = ref(null);

const triggerFileSelect = () => {
  fileInputRef.value?.click();
};

const handleFileSelect = (e) => {
  if (e.target.files) {
    addFilesToQueue(Array.from(e.target.files));
  }
};

const handleDrop = (e) => {
  isDragging.value = false;
  if (e.dataTransfer.files) {
    addFilesToQueue(Array.from(e.dataTransfer.files));
  }
};

const addFilesToQueue = (files) => {
  const pdfFiles = files.filter((f) => f.type === 'application/pdf' || f.name.endsWith('.pdf'));
  if (pdfFiles.length === 0) {
    alert('Only PDF files are supported.');
    return;
  }

  const newItems = pdfFiles.map((file) => ({
    id: Math.random().toString(36).substring(2, 9),
    file,
    status: 'pending',
  }));

  queue.value.push(...newItems);
  processQueue();
};

const processQueue = async () => {
  if (isProcessing.value) return;
  isProcessing.value = true;

  const pendingItems = queue.value.filter((item) => item.status === 'pending');
  if (pendingItems.length === 0) {
    isProcessing.value = false;
    return;
  }

  for (const item of pendingItems) {
    item.status = 'screening';

    try {
      const formData = new FormData();
      let res;
      if (props.jobId) {
        formData.append('jobId', props.jobId);
        formData.append('files', item.file);
        res = await fetch('/api/screen', {
          method: 'POST',
          body: formData,
        });
      } else {
        formData.append('files', item.file);
        res = await fetch('/api/screen-global', {
          method: 'POST',
          body: formData,
        });
      }

      const data = await res.json();
      if (!res.ok || (data.errors && data.errors.length > 0)) {
        const errMsg = data.errors?.[0]?.error || data.detail || 'Screening failed';
        item.status = 'error';
        item.errorMsg = errMsg;
      } else {
        item.status = 'success';
        if (data.candidates && data.candidates.length > 0) {
          emit('upload-success', data.candidates);
        }
      }
    } catch (err) {
      item.status = 'error';
      item.errorMsg = err.message || 'Network error occurred';
    }
  }

  isProcessing.value = false;
};

const getStatusText = (status) => {
  switch (status) {
    case 'pending': return 'In Queue';
    case 'uploading': return 'Uploading file...';
    case 'screening': return 'Gemini AI Screening...';
    case 'success': return 'Completed';
    case 'error': return 'Failed';
    default: return '';
  }
};

const hasFinishedItems = computed(() =>
  queue.value.some((item) => item.status === 'success' || item.status === 'error')
);

const clearCompleted = () => {
  queue.value = queue.value.filter((item) => item.status !== 'success' && item.status !== 'error');
};
</script>
