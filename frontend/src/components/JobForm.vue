<template>
  <div className="modal-overlay">
    <div className="modal-content">
      <div className="modal-header">
        <h2 style="display: flex; align-items: center; gap: 0.5rem;">
          <Sparkles v-if="useAI" :size="20" className="text-success" />
          <Plus v-else :size="20" />
          {{ useAI ? 'Generate Job with AI' : 'Create Job Position' }}
        </h2>
        <button className="modal-close" @click="$emit('close')">
          <X :size="20" />
        </button>
      </div>

      <div
        v-if="error"
        style="background-color: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.2); border-radius: 8px; padding: 0.75rem 1rem; color: #f87171; font-size: 0.875rem; margin-bottom: 1.25rem;"
      >
        {{ error }}
      </div>

      <div style="display: flex; gap: 0.5rem; margin-bottom: 1.5rem;">
        <button
          type="button"
          :class="['btn', useAI ? 'btn-primary' : 'btn-secondary']"
          style="flex: 1; padding: 0.5rem;"
          @click="useAI = true"
        >
          <Sparkles :size="16" /> AI Generator
        </button>
        <button
          type="button"
          :class="['btn', !useAI ? 'btn-primary' : 'btn-secondary']"
          style="flex: 1; padding: 0.5rem;"
          @click="useAI = false"
        >
          Manual Entry
        </button>
      </div>

      <form @submit.prevent="handleSubmit">
        <div v-if="useAI" className="form-group">
          <label>Paste Job Description</label>
          <textarea
            className="form-control"
            style="min-height: 200px;"
            placeholder="Paste the raw job description here. Gemini AI will analyze it to extract the job title, department, skills, target experience, and education requirements automatically..."
            v-model="description"
            :disabled="loading"
          ></textarea>
          <span style="font-size: 0.8rem; color: var(--text-muted); margin-top: 0.5rem; display: block;">
            Tip: The more detailed the description, the better the AI extracts key skills.
          </span>
        </div>

        <div v-else>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 1rem;">
            <div className="form-group">
              <label>Job Title</label>
              <input
                type="text"
                className="form-control"
                placeholder="e.g. Senior React Developer"
                v-model="title"
                :disabled="loading"
              />
            </div>
            <div className="form-group">
              <label>Department</label>
              <input
                type="text"
                className="form-control"
                placeholder="e.g. Technology"
                v-model="department"
                :disabled="loading"
              />
            </div>
          </div>

          <div className="form-group">
            <label>Description (Optional)</label>
            <textarea
              className="form-control"
              placeholder="Enter a brief summary of the role..."
              v-model="description"
              :disabled="loading"
            ></textarea>
          </div>

          <div style="display: grid; grid-template-columns: 120px 1fr; gap: 1rem;">
            <div className="form-group">
              <label>Exp. (Years)</label>
              <input
                type="number"
                min="0"
                className="form-control"
                v-model.number="experienceYears"
                :disabled="loading"
              />
            </div>
            <div className="form-group">
              <label>Target Education</label>
              <input
                type="text"
                className="form-control"
                placeholder="e.g. Bachelor's Degree in Computer Science"
                v-model="education"
                :disabled="loading"
              />
            </div>
          </div>

          <div className="form-group">
            <label>Required Skills</label>
            <div style="display: flex; gap: 0.5rem; margin-bottom: 0.5rem;">
              <input
                type="text"
                className="form-control"
                placeholder="Add a required skill (e.g. TypeScript)"
                v-model="currentSkill"
                @keypress.enter.prevent="addSkill"
                :disabled="loading"
              />
              <button type="button" className="btn btn-secondary" @click="addSkill" :disabled="loading">
                Add
              </button>
            </div>
            <div style="display: flex; flex-wrap: wrap; gap: 0.5rem; margin-top: 0.5rem;">
              <span
                v-for="(skill, index) in skills"
                :key="index"
                style="background-color: rgba(255, 255, 255, 0.05); border: 1px solid var(--border-color); padding: 0.25rem 0.6rem; border-radius: 6px; font-size: 0.85rem; display: inline-flex; align-items: center; gap: 0.35rem;"
              >
                {{ skill }}
                <Trash
                  :size="12"
                  style="cursor: pointer; color: #f87171;"
                  @click="removeSkill(index)"
                />
              </span>
              <span v-if="skills.length === 0" style="font-size: 0.85rem; color: var(--text-muted);">
                No skills added yet.
              </span>
            </div>
          </div>
        </div>

        <div className="form-actions">
          <button type="button" className="btn btn-secondary" @click="$emit('close')" :disabled="loading">
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" :disabled="loading">
            <template v-if="loading">
              <div className="spinner"></div>
              <span>{{ useAI ? 'Analyzing...' : 'Creating...' }}</span>
            </template>
            <template v-else>
              <span>{{ useAI ? 'Generate Job & Requirements' : 'Create Job Position' }}</span>
            </template>
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue';
import { X, Sparkles, Plus, Trash } from '@lucide/vue';

const emit = defineEmits(['close', 'created']);

const useAI = ref(true);
const loading = ref(false);
const error = ref('');

const title = ref('');
const department = ref('');
const description = ref('');
const experienceYears = ref(2);
const education = ref('');
const skills = ref([]);
const currentSkill = ref('');

const addSkill = () => {
  if (currentSkill.value.trim() && !skills.value.includes(currentSkill.value.trim())) {
    skills.value.push(currentSkill.value.trim());
    currentSkill.value = '';
  }
};

const removeSkill = (index) => {
  skills.value.splice(index, 1);
};

const handleSubmit = async () => {
  loading.value = true;
  error.value = '';

  try {
    let payload;
    if (useAI.value) {
      if (!description.value.trim()) {
        throw new Error('Please enter a job description for the AI to analyze.');
      }
      payload = {
        description: description.value,
        useAI: true,
      };
    } else {
      if (!title.value.trim() || !department.value.trim()) {
        throw new Error('Please fill in the Job Title and Department.');
      }
      payload = {
        title: title.value,
        department: department.value,
        description: description.value,
        requirements: {
          skills: skills.value,
          experienceYears: Number(experienceYears.value),
          education: education.value,
        },
        useAI: false,
      };
    }

    const res = await fetch('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });

    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || data.error || 'Failed to create job position.');
    }

    emit('created', data);
    emit('close');
  } catch (err) {
    error.value = err.message || 'An unexpected error occurred.';
  } finally {
    loading.value = false;
  }
};
</script>
