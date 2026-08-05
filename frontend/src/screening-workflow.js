export const SPECIALISTS = [
  {
    key: 'skill_evaluator',
    label: 'Keahlian',
    requirementTypes: ['skill'],
  },
  {
    key: 'experience_evaluator',
    label: 'Pengalaman relevan',
    requirementTypes: ['experience', 'responsibility'],
  },
  {
    key: 'education_evaluator',
    label: 'Pendidikan',
    requirementTypes: ['education', 'certification'],
  },
  {
    key: 'achievement_evaluator',
    label: 'Dampak dan pencapaian',
    requirementTypes: ['achievement'],
  },
  {
    key: 'domain_evaluator',
    label: 'Domain bisnis',
    requirementTypes: ['domain_knowledge'],
  },
  {
    key: 'career_consistency_evaluator',
    label: 'Konsistensi karier',
    requirementTypes: ['career_consistency'],
    advisory: true,
  },
];

const terminalRunStatuses = new Set(['completed', 'manual_review', 'failed', 'cancelled']);

function criterionBelongsToSpecialist(criterion, specialist) {
  if (criterion.specialist_name) return criterion.specialist_name === specialist.key;
  return specialist.requirementTypes.includes(criterion.requirement_type);
}

function average(values) {
  if (!values.length) return null;
  return Math.round(values.reduce((total, value) => total + Number(value || 0), 0) / values.length);
}

export function buildAgentWorkflow(run) {
  const criteria = run?.criteria || [];
  const career = run?.orchestration_details?.career_consistency || null;
  const terminal = terminalRunStatuses.has(run?.status);

  return SPECIALISTS.map((specialist) => {
    if (specialist.advisory) {
      const available = Boolean(career && !['not_available', 'unavailable'].includes(career.status));
      return {
        ...specialist,
        status: !run
          ? 'waiting'
          : !terminal
            ? 'running'
            : available
              ? 'completed'
              : 'unavailable',
        assessmentCount: available ? 1 : 0,
        averageScore: null,
        version: career?.specialist_version || null,
        analysis: career?.analysis || {},
        affectsScore: false,
        affectsRecommendation: false,
      };
    }

    const assessments = criteria.filter((criterion) => (
      criterionBelongsToSpecialist(criterion, specialist)
    ));
    const manualReview = assessments.some((criterion) => (
      ['manual_review', 'contradictory'].includes(criterion.match_status)
    ));
    const version = assessments.find((criterion) => criterion.specialist_version)?.specialist_version || null;

    return {
      ...specialist,
      status: !run
        ? 'waiting'
        : !terminal
          ? 'running'
          : !assessments.length
            ? 'not_applicable'
            : manualReview
              ? 'needs_review'
              : 'completed',
      assessmentCount: assessments.length,
      averageScore: average(assessments.map((criterion) => criterion.normalized_score)),
      version,
      assessments,
      analysis: assessments[0]?.specialist_analysis || {},
      affectsScore: true,
      affectsRecommendation: true,
    };
  });
}

export function buildRagSummary(run) {
  const criteria = run?.criteria || [];
  const evidence = criteria.flatMap((criterion) => criterion.evidence || []);
  return {
    criterionCount: criteria.length,
    evidenceCount: evidence.length,
    selectedCount: evidence.filter((item) => item.llm_selected).length,
    denseCount: evidence.filter((item) => item.matched_by?.includes('dense')).length,
    keywordCount: evidence.filter((item) => item.matched_by?.includes('keyword')).length,
    strongCount: evidence.filter((item) => item.strength === 'strong').length,
    embeddingModel: run?.embedding_model || null,
    retrievalVersion: run?.retrieval_version || null,
    queryVersion: run?.query_version || null,
    rerankerVersion: run?.reranker_version || null,
  };
}

export function buildSkillCoverage(run) {
  const skills = (run?.criteria || []).filter((criterion) => (
    criterion.requirement_type === 'skill'
  ));
  const matched = skills.filter((criterion) => (
    ['matched', 'partial'].includes(criterion.match_status)
    && Number(criterion.normalized_score || 0) > 0
  ));

  return {
    matched: matched.length,
    total: skills.length,
  };
}

export function mergeCanonicalEvidence(run, response) {
  if (!run || !response?.criteria?.length) return run;
  const evidenceByCriterion = new Map(
    response.criteria.map((criterion) => [criterion.id, criterion.evidence || []]),
  );
  return {
    ...run,
    criteria: (run.criteria || []).map((criterion) => ({
      ...criterion,
      evidence: evidenceByCriterion.get(criterion.id) || criterion.evidence || [],
    })),
  };
}

export function buildPipelineStages({ documentStatus, run, smartMapping }) {
  const documentState = documentStatus?.status || 'queued';
  const documentReady = documentState === 'ready';
  const documentFailed = ['failed', 'manual_review'].includes(documentState);
  const runTerminal = terminalRunStatuses.has(run?.status);

  return [
    {
      key: 'ingestion',
      label: 'CV tersimpan',
      status: documentStatus ? 'completed' : 'waiting',
    },
    {
      key: 'parsing',
      label: 'Teks dan profil',
      status: documentFailed
        ? 'needs_review'
        : documentReady
          ? 'completed'
          : ['parsing', 'normalizing', 'extracting'].includes(documentState)
            ? 'running'
            : 'waiting',
    },
    {
      key: 'indexing',
      label: 'Bukti terindeks',
      status: documentFailed
        ? 'blocked'
        : documentReady
          ? 'completed'
          : ['chunking', 'embedding', 'indexing'].includes(documentState)
            ? 'running'
            : 'waiting',
    },
    {
      key: 'mapping',
      label: 'Smart mapping',
      status: smartMapping?.status === 'completed' || smartMapping?.status === 'completed_with_failures'
        ? 'completed'
        : ['queued', 'processing'].includes(smartMapping?.status)
          ? 'running'
          : documentReady
            ? 'waiting'
            : 'blocked',
    },
    {
      key: 'screening',
      label: 'RAG dan agent',
      status: !run
        ? documentReady ? 'waiting' : 'blocked'
        : runTerminal
          ? run.status === 'failed' ? 'failed' : 'completed'
          : 'running',
    },
    {
      key: 'review',
      label: 'Siap ditinjau HR',
      status: run?.status === 'completed' || run?.status === 'manual_review'
        ? 'completed'
        : run?.status === 'failed'
          ? 'blocked'
          : 'waiting',
    },
  ];
}
