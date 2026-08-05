import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildAgentWorkflow,
  buildPipelineStages,
  buildRagSummary,
  buildSkillCoverage,
  mergeCanonicalEvidence,
} from '../src/screening-workflow.js';

const criterion = (overrides = {}) => ({
  id: 1,
  requirement_type: 'skill',
  specialist_name: 'skill_evaluator',
  specialist_version: 'skill-evaluator-v1',
  specialist_analysis: { evidence_level: 4 },
  match_status: 'matched',
  normalized_score: 90,
  evidence: [],
  ...overrides,
});

test('agent workflow exposes all six specialists and explicit applicability', () => {
  const workflow = buildAgentWorkflow({
    status: 'completed',
    criteria: [criterion()],
    orchestration_details: {
      career_consistency: {
        status: 'matched',
        specialist_version: 'career-consistency-evaluator-v1',
        analysis: { progression_signal: 'stable' },
        affects_score: false,
        affects_recommendation: false,
      },
    },
  });

  assert.equal(workflow.length, 6);
  assert.equal(workflow[0].status, 'completed');
  assert.equal(workflow[0].averageScore, 90);
  assert.equal(workflow[1].status, 'not_applicable');
  assert.equal(workflow[5].status, 'completed');
  assert.equal(workflow[5].affectsScore, false);
});

test('RAG summary counts retrieval provenance and selected evidence', () => {
  const summary = buildRagSummary({
    embedding_model: 'embedding-model',
    retrieval_version: 'retrieval-v1',
    criteria: [
      criterion({
        evidence: [
          { matched_by: ['dense', 'keyword'], llm_selected: true, strength: 'strong' },
          { matched_by: ['dense'], llm_selected: false, strength: 'moderate' },
        ],
      }),
    ],
  });

  assert.deepEqual(summary, {
    criterionCount: 1,
    evidenceCount: 2,
    selectedCount: 1,
    denseCount: 2,
    keywordCount: 1,
    strongCount: 1,
    embeddingModel: 'embedding-model',
    retrievalVersion: 'retrieval-v1',
    queryVersion: null,
    rerankerVersion: null,
  });
});

test('skill coverage counts only skills with evidence, without treating missing skills as disqualifying', () => {
  const coverage = buildSkillCoverage({
    criteria: [
      criterion({ id: 1, match_status: 'matched', normalized_score: 95 }),
      criterion({ id: 2, match_status: 'partial', normalized_score: 35 }),
      criterion({ id: 3, match_status: 'not_found', normalized_score: 0 }),
      criterion({ id: 4, requirement_type: 'experience', match_status: 'matched', normalized_score: 100 }),
    ],
  });

  assert.deepEqual(coverage, { matched: 2, total: 3 });
});

test('canonical evidence response replaces stale evidence on the run', () => {
  const run = { criteria: [criterion({ evidence: [{ id: 10, quoted_text: 'stale' }] })] };
  const merged = mergeCanonicalEvidence(run, {
    criteria: [{ id: 1, evidence: [{ id: 11, quoted_text: 'canonical' }] }],
  });

  assert.equal(merged.criteria[0].evidence[0].quoted_text, 'canonical');
});

test('pipeline reaches HR review only after a terminal screening run', () => {
  const stages = buildPipelineStages({
    documentStatus: { status: 'ready' },
    smartMapping: { status: 'completed' },
    run: { status: 'completed' },
  });

  assert.ok(stages.every((stage) => stage.status === 'completed'));
});
