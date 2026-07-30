<template>
  <div className="modal-overlay">
    <div className="modal-content" style="max-width: 1000px; width: 95%;">
      <div className="modal-header">
        <h2 style="font-size: 1.4rem;">Candidate Side-by-Side Comparison</h2>
        <button className="modal-close" @click="$emit('close')">
          <X :size="20" />
        </button>
      </div>

      <div v-if="candidates.length === 0" style="padding: 3rem; text-align: center; color: var(--text-secondary);">
        No candidates selected for comparison. Close and select candidates first.
      </div>

      <div v-else className="table-container" style="max-height: 75vh; overflow-y: auto;">
        <div className="compare-matrix-grid" :style="{ gridTemplateColumns: '180px repeat(' + candidates.length + ', 1fr)' }">
          <!-- Row Labels -->
          <div className="matrix-label-col">
            <div className="matrix-row-label">Fit Assessment</div>
            <div className="matrix-row-label">Overall Rating</div>
            <div className="matrix-row-label">Technical Fit</div>
            <div className="matrix-row-label">Experience Fit</div>
            <div className="matrix-row-label">Education Fit</div>
            <div className="matrix-row-label">Total Exp. (Yrs)</div>
            <div className="matrix-row-label">Key Matched Skills</div>
            <div className="matrix-row-label">Missing Target Skills</div>
            <div className="matrix-row-label">Strengths</div>
            <div className="matrix-row-label">Red Flags / Warnings</div>
          </div>

          <!-- Candidate Columns -->
          <div v-for="c in candidates" :key="c.id" className="matrix-candidate-col">
            <div className="matrix-candidate-header">
              <button
                className="drawer-close"
                style="position: absolute; top: 0.25rem; right: 0.25rem; padding: 0.2rem;"
                @click="$emit('remove-candidate', c.id)"
                title="Remove from comparison"
              >
                <X :size="14" />
              </button>
              <span className="matrix-candidate-name">{{ c.name }}</span>
              <span style="font-size: 0.75rem; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%;">
                {{ c.fileName }}
              </span>
            </div>

            <!-- Fit Status -->
            <div className="matrix-candidate-cell">
              <span :class="['fit-badge', c.fitStatus.toLowerCase()]">{{ c.fitStatus }}</span>
            </div>

            <!-- Overall Rating -->
            <div className="matrix-candidate-cell" :style="{ fontSize: '1.25rem', fontWeight: 'bold', color: getScoreColor(c.overallScore) }">
              {{ c.overallScore }} / 100
            </div>

            <!-- Scores -->
            <div className="matrix-candidate-cell">{{ c.scores.technical }} / 100</div>
            <div className="matrix-candidate-cell">{{ c.scores.experience }} / 100</div>
            <div className="matrix-candidate-cell">{{ c.scores.education }} / 100</div>
            <div className="matrix-candidate-cell">{{ c.experienceYears }} Years</div>

            <!-- Matched Skills -->
            <div className="matrix-candidate-cell vertical-list left-aligned">
              <div style="display: flex; flex-wrap: wrap; gap: 0.25rem;">
                <span
                  v-for="(skill, idx) in c.skillsMatched.slice(0, 8)"
                  :key="idx"
                  style="font-size: 0.75rem; padding: 0.15rem 0.4rem; border-radius: 4px; background-color: rgba(16, 185, 129, 0.05); border: 1px solid rgba(16, 185, 129, 0.15); color: #6ee7b7;"
                >
                  {{ skill }}
                </span>
                <span v-if="!c.skillsMatched || c.skillsMatched.length === 0" style="color: var(--text-muted); font-size: 0.8rem;">None</span>
                <span v-if="c.skillsMatched && c.skillsMatched.length > 8" style="color: var(--text-muted); font-size: 0.75rem;">+{{ c.skillsMatched.length - 8 }} more</span>
              </div>
            </div>

            <!-- Missing Skills -->
            <div className="matrix-candidate-cell vertical-list left-aligned">
              <div style="display: flex; flex-wrap: wrap; gap: 0.25rem;">
                <span
                  v-for="(skill, idx) in c.skillsMissing.slice(0, 8)"
                  :key="idx"
                  style="font-size: 0.75rem; padding: 0.15rem 0.4rem; border-radius: 4px; background-color: rgba(239, 68, 68, 0.05); border: 1px solid rgba(239, 68, 68, 0.15); color: #fca5a5;"
                >
                  {{ skill }}
                </span>
                <span v-if="!c.skillsMissing || c.skillsMissing.length === 0" style="color: var(--excellent); font-size: 0.8rem; display: inline-flex; align-items: center; gap: 0.2rem;">
                  <CheckCircle :size="12" /> Complete
                </span>
                <span v-if="c.skillsMissing && c.skillsMissing.length > 8" style="color: var(--text-muted); font-size: 0.75rem;">+{{ c.skillsMissing.length - 8 }} more</span>
              </div>
            </div>

            <!-- Strengths -->
            <div className="matrix-candidate-cell vertical-list left-aligned" style="min-height: 120px;">
              <ul style="padding-left: 1rem; color: var(--text-secondary); font-size: 0.8rem; line-height: 1.4;">
                <li v-for="(s, idx) in c.strengths.slice(0, 3)" :key="idx" style="margin-bottom: 0.25rem;">{{ s }}</li>
                <li v-if="!c.strengths || c.strengths.length === 0">None noted.</li>
              </ul>
            </div>

            <!-- Red Flags -->
            <div className="matrix-candidate-cell vertical-list left-aligned" style="min-height: 120px;">
              <ul style="padding-left: 1rem; color: var(--text-secondary); font-size: 0.8rem; line-height: 1.4;">
                <li v-for="(rf, idx) in c.redFlags.slice(0, 3)" :key="idx" style="margin-bottom: 0.25rem;">{{ rf }}</li>
                <li v-if="!c.redFlags || c.redFlags.length === 0" style="display: inline-flex; align-items: center; gap: 0.2rem; color: var(--excellent);">
                  <CheckCircle :size="12" /> Clear
                </li>
              </ul>
            </div>
          </div>
        </div>
      </div>

      <div className="form-actions">
        <button type="button" className="btn btn-secondary" @click="$emit('close')">
          Close Comparison
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { X, CheckCircle } from '@lucide/vue';

defineProps({
  candidates: {
    type: Array,
    default: () => [],
  },
});

defineEmits(['close', 'remove-candidate']);

const getScoreColor = (score) => {
  if (score >= 85) return 'var(--excellent)';
  if (score >= 70) return 'var(--good)';
  if (score >= 50) return 'var(--potential)';
  return 'var(--unsuitable)';
};
</script>
