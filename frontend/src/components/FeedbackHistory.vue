<template>
  <section v-if="items.length" class="feedback-history">
    <div class="section-heading">
      <div>
        <h2>Riwayat Koreksi HR</h2>
        <p>Catatan ini tidak mengubah hasil AI secara diam-diam dan tetap dapat diaudit.</p>
      </div>
    </div>
    <div class="feedback-list">
      <article v-for="item in items" :key="item.id">
        <span><History :size="16" /></span>
        <div>
          <b>{{ feedbackLabel(item.feedback_type) }}</b>
          <p>{{ item.comment }}</p>
          <small>
            {{ fieldLabel(item.field_name) }}: {{ displayValue(item.original_value) }}
            <ArrowRight :size="12" /> {{ displayValue(item.corrected_value) }}
          </small>
        </div>
        <time :datetime="item.created_at">{{ formatDate(item.created_at) }}</time>
      </article>
    </div>
  </section>
</template>

<script setup>
import { ArrowRight, History } from '@lucide/vue';

defineProps({
  items: { type: Array, default: () => [] },
});

function feedbackLabel(value) {
  return {
    extraction_correction: 'Koreksi ekstraksi',
    match_correction: 'Koreksi kecocokan',
    evidence_correction: 'Koreksi bukti',
    score_correction: 'Koreksi skor',
    ranking_correction: 'Koreksi peringkat',
  }[value] || 'Koreksi HR';
}

function fieldLabel(value) {
  return {
    match_status: 'Status kecocokan',
    normalized_score: 'Skor',
    evidence: 'Bukti',
    rank: 'Peringkat',
  }[value] || value;
}

function displayValue(value) {
  if (value == null) return 'kosong';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value).replaceAll('_', ' ');
}

function formatDate(value) {
  if (!value) return '';
  return new Intl.DateTimeFormat('id-ID', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value));
}
</script>
