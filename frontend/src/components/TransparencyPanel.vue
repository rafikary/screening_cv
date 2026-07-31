<template>
  <section class="transparency-panel">
    <div class="section-heading">
      <div>
        <h2>Alasan di balik skor</h2>
        <p>Setiap penilaian ditautkan ke bagian CV yang menjadi bukti.</p>
      </div>
    </div>

    <div v-if="run.criteria?.length" class="criteria-accordion">
      <details v-for="criterion in run.criteria" :key="criterion.id">
        <summary>
          <span>
            <b>{{ criterion.requirement_name }}</b>
            <small>{{ matchLabel(criterion.match_status) }}</small>
          </span>
          <strong>{{ Math.round(Number(criterion.normalized_score)) }}</strong>
        </summary>
        <div class="criterion-detail">
          <p>{{ criterion.reason }}</p>
          <div v-if="criterion.evidence?.length" class="evidence-list">
            <blockquote v-for="evidence in criterion.evidence" :key="evidence.id">
              <p>{{ evidence.quoted_text || 'Kutipan telah disembunyikan.' }}</p>
              <footer>Halaman {{ evidence.source_page }} · {{ evidence.section }}</footer>
            </blockquote>
          </div>
          <p v-else class="empty-copy">Tidak ada bukti yang cukup pada CV untuk kriteria ini.</p>
          <button class="text-action" type="button" @click="$emit('correct', criterion)">
            <MessageSquareText :size="15" /> Koreksi penilaian
          </button>
        </div>
      </details>
    </div>

    <details class="technical-disclosure">
      <summary>Detail teknis proses</summary>
      <dl>
        <div><dt>Versi kriteria</dt><dd>{{ run.requirement_version }}</dd></div>
        <div><dt>Model pemahaman</dt><dd>{{ run.embedding_model }}</dd></div>
        <div><dt>Model penilai</dt><dd>{{ run.evaluator_model }}</dd></div>
        <div><dt>Versi perhitungan</dt><dd>{{ run.scoring_version }}</dd></div>
      </dl>
    </details>
  </section>
</template>

<script setup>
import { MessageSquareText } from '@lucide/vue';

defineProps({
  run: { type: Object, required: true },
});

defineEmits(['correct']);

const labels = {
  matched: 'Bukti kuat ditemukan',
  partial: 'Sebagian bukti ditemukan',
  not_found: 'Bukti belum ditemukan',
  contradictory: 'Ada informasi yang bertentangan',
  manual_review: 'Perlu diperiksa HR',
};

function matchLabel(status) {
  return labels[status] || 'Belum dinilai';
}
</script>
