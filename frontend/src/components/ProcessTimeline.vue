<template>
  <section class="process-card" aria-labelledby="process-title">
    <div class="section-heading">
      <div>
        <h2 id="process-title">Proses CV</h2>
        <p>{{ summary }}</p>
      </div>
      <span :class="['status-badge', statusTone]">{{ statusLabel }}</span>
    </div>

    <ol class="process-steps">
      <li
        v-for="(step, index) in steps"
        :key="step.key"
        :class="{ complete: index < currentIndex, current: index === currentIndex, failed: isFailed && index === currentIndex }"
      >
        <span class="step-icon">
          <Check v-if="index < currentIndex" :size="14" />
          <AlertTriangle v-else-if="isFailed && index === currentIndex" :size="14" />
          <LoaderCircle v-else-if="index === currentIndex && isWorking" :size="14" />
          <Circle v-else :size="12" />
        </span>
        <span>
          <b>{{ step.label }}</b>
          <small>{{ step.description }}</small>
        </span>
      </li>
    </ol>

    <div v-if="isWorking" class="process-progress" aria-live="polite">
      <span :style="{ width: `${safeProgress}%` }"></span>
    </div>
    <p v-if="failureCode" class="process-error">Kode kendala: {{ failureCode }}</p>
  </section>
</template>

<script setup>
import { computed } from 'vue';
import { AlertTriangle, Check, Circle, LoaderCircle } from '@lucide/vue';

const props = defineProps({
  status: { type: String, default: 'queued' },
  progress: { type: Number, default: 0 },
  failureCode: { type: String, default: '' },
});

const steps = [
  { key: 'uploaded', label: 'CV diterima', description: 'File tersimpan dengan aman.' },
  { key: 'reading', label: 'Membaca CV', description: 'Teks dan bagian CV sedang dikenali.' },
  { key: 'profile', label: 'Menyusun profil', description: 'Pengalaman dan keahlian dirangkum.' },
  { key: 'ready', label: 'Siap dicocokkan', description: 'HR dapat melihat hasil terhadap posisi.' },
];

const statusIndex = {
  uploading: 0,
  queued: 0,
  downloading: 1,
  parsing: 1,
  normalizing: 1,
  extracting: 2,
  chunking: 2,
  embedding: 2,
  indexing: 2,
  ready: 3,
  manual_review: 2,
  failed: 2,
};

const statusCopy = {
  uploading: ['Mengunggah', 'CV sedang diunggah.'],
  queued: ['Menunggu', 'CV sudah masuk antrean dan akan segera dibaca.'],
  downloading: ['Mengambil file', 'File sedang disiapkan untuk dibaca.'],
  parsing: ['Membaca CV', 'Sistem sedang mengenali isi dan halaman CV.'],
  normalizing: ['Merapikan isi', 'Teks CV sedang dirapikan agar mudah dianalisis.'],
  extracting: ['Menyusun profil', 'Pengalaman dan keahlian sedang dirangkum.'],
  chunking: ['Menyiapkan bukti', 'Bagian penting CV sedang dipetakan.'],
  embedding: ['Memahami konteks', 'Sistem sedang memahami makna isi CV.'],
  indexing: ['Hampir selesai', 'Bukti sedang disiapkan untuk pencocokan.'],
  ready: ['Siap', 'CV selesai diproses dan siap dicocokkan.'],
  manual_review: ['Perlu diperiksa', 'Sebagian isi CV perlu diperiksa oleh HR.'],
  failed: ['Terhenti', 'Proses belum selesai dan dapat dicoba kembali.'],
};

const currentIndex = computed(() => statusIndex[props.status] ?? 0);
const isWorking = computed(() => !['ready', 'manual_review', 'failed'].includes(props.status));
const isFailed = computed(() => props.status === 'failed');
const safeProgress = computed(() => Math.max(4, Math.min(100, props.progress || currentIndex.value * 28)));
const statusLabel = computed(() => statusCopy[props.status]?.[0] || 'Diproses');
const summary = computed(() => statusCopy[props.status]?.[1] || 'Status terbaru sedang diperbarui.');
const statusTone = computed(() => {
  if (props.status === 'ready') return 'positive';
  if (props.status === 'failed') return 'negative';
  if (props.status === 'manual_review') return 'warning';
  return 'info';
});
</script>
