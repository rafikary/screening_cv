import { expect, request as playwrightRequest, test } from '@playwright/test';

const API_URL = 'http://127.0.0.1:8000';
const API_HEADERS = {
  'X-Organization-Id': '1',
  'X-User-Id': '1',
};
const JOB_TITLE = `E2E AI Platform Recruiter ${Date.now()}`;

function pdfEscape(value) {
  return value.replaceAll('\\', '\\\\').replaceAll('(', '\\(').replaceAll(')', '\\)');
}

function buildCvPdf() {
  const lines = [
    'ADITYA PRATAMA',
    'Senior AI Platform Engineer',
    'Email: aditya.e2e@example.com | Phone: +62 812 5555 0101 | Jakarta, Indonesia',
    'PROFESSIONAL SUMMARY',
    'AI engineer with six years building production RAG, agentic workflows, and evaluation harnesses.',
    'WORK EXPERIENCE',
    'Lead AI Engineer, Nusantara Enterprise Systems, January 2023 - Present',
    'Owned Python FastAPI RAG platform with OpenAI SDK, Agno, PostgreSQL, pgvector, and Docker.',
    'Designed multi-agent orchestration, hybrid retrieval, reranking, evidence evaluation, and HR review.',
    'Deployed procurement and finance ERP workflows used by 120 recruiters.',
    'Reduced document review time by 45 percent and improved grounded precision from 71 to 91 percent.',
    'Machine Learning Engineer, Merdeka Data Labs, June 2020 - December 2022',
    'Built Python classification pipelines, feature engineering, model monitoring, SQL, and production APIs.',
    'Software Engineer, Garuda Digital, July 2018 - May 2020',
    'Developed REST APIs and PostgreSQL services for inventory and business workflow applications.',
    'SKILLS',
    'Python, FastAPI, OpenAI SDK, Agno, RAG, prompt engineering, hybrid retrieval, reranking,',
    'PostgreSQL, pgvector, Docker, Git, model evaluation, machine learning, and SQL.',
    'EDUCATION',
    'Bachelor of Computer Science, Universitas Indonesia, 2014 - 2018.',
    'Coursework: artificial intelligence, information retrieval, databases, and software engineering.',
  ];
  const stream = [
    'BT',
    '/F1 9 Tf',
    '42 800 Td',
    '11 TL',
    ...lines.flatMap((line, index) => [index ? 'T*' : '', `(${pdfEscape(line)}) Tj`]).filter(Boolean),
    'ET',
  ].join('\n');
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}\nendstream`,
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = [0];
  for (let index = 0; index < objects.length; index += 1) {
    offsets.push(Buffer.byteLength(pdf));
    pdf += `${index + 1} 0 obj\n${objects[index]}\nendobj\n`;
  }
  const xrefOffset = Buffer.byteLength(pdf);
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  pdf += offsets.slice(1).map((offset) => `${String(offset).padStart(10, '0')} 00000 n \n`).join('');
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`;
  return Buffer.from(pdf);
}

async function json(response, expectedStatus) {
  const body = await response.json().catch(() => null);
  expect(response.status(), JSON.stringify(body)).toBe(expectedStatus);
  return body;
}

test('complete recruiter workflow uses ingestion, RAG, all agents, critic, and HR feedback', async ({ page }) => {
  const apiContext = await playwrightRequest.newContext({
    baseURL: API_URL,
    extraHTTPHeaders: API_HEADERS,
  });
  const api = {
    get: (path, options) => apiContext.get(`/api/v1${path}`, options),
    post: (path, options) => apiContext.post(`/api/v1${path}`, options),
    put: (path, options) => apiContext.put(`/api/v1${path}`, options),
    delete: (path, options) => apiContext.delete(`/api/v1${path}`, options),
  };
  let vacancyId = null;
  let candidateId = null;
  const browserErrors = [];
  page.on('pageerror', (event) => browserErrors.push(`page: ${event.message}`));
  page.on('console', (event) => {
    if (event.type() === 'error') browserErrors.push(`console: ${event.text()}`);
  });
  page.on('response', (response) => {
    if (response.url().includes('/api/') && response.status() >= 500) {
      browserErrors.push(`http ${response.status()}: ${response.url()}`);
    }
  });

  try {
    const vacancy = await json(await api.post('/vacancies', {
      data: {
        title: JOB_TITLE,
        department: 'AI Platform',
        description: 'Evidence-grounded AI platform role for production RAG and enterprise workflows.',
      },
    }), 201);
    vacancyId = vacancy.id;

    await json(await api.put(`/vacancies/${vacancyId}/requirements`, {
      data: {
        requirements: [
          { type: 'skill', name: 'Production Python RAG and OpenAI SDK', description: 'Build grounded RAG services with Python.', required: true, weight: 20 },
          { type: 'experience', name: 'Four years relevant AI platform experience', description: 'Own production AI platform delivery.', required: true, weight: 20, minimum_value: 4, unit: 'years' },
          { type: 'education', name: 'Computer science or equivalent qualification', description: 'Relevant formal or equivalent learning.', required: false, weight: 20 },
          { type: 'achievement', name: 'Measured production impact', description: 'Demonstrate quantified impact from shipped systems.', required: true, weight: 20 },
          { type: 'domain_knowledge', name: 'Enterprise ERP and procurement workflows', description: 'Understand enterprise business workflows.', required: false, weight: 20 },
        ],
      },
    }), 201);
    await json(await api.post(`/vacancies/${vacancyId}/publish`, { data: {} }), 200);

    await page.addInitScript(() => {
      localStorage.setItem('screening-workspace', JSON.stringify({ organizationId: 1, userId: 1 }));
    });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Talent Screening & Pipeline' })).toBeVisible();
    await expect(page.getByText('Upload CV saja. Sistem mengekstrak profil')).toBeVisible();

    await page.getByRole('button', { name: /Tambah kandidat dan upload CV/i }).click();
    await page.locator('.candidate-modal input[type="file"]').setInputFiles({
      name: 'aditya-pratama-e2e.pdf',
      mimeType: 'application/pdf',
      buffer: buildCvPdf(),
    });
    const intakeResponsePromise = page.waitForResponse((response) => (
      response.url().endsWith('/api/v1/candidates/intake') && response.request().method() === 'POST'
    ));
    await page.getByRole('button', { name: 'Upload & Proses Otomatis' }).click();
    const intakeResponse = await intakeResponsePromise;
    const intake = await intakeResponse.json();
    expect(intakeResponse.status(), JSON.stringify(intake)).toBe(201);
    candidateId = intake.candidate.id;
    const documentId = intake.document.id;
    await expect(page.getByRole('heading', { name: 'Proses CV' })).toBeVisible();

    let latestDocumentStatus = null;
    await expect.poll(async () => {
      const response = await api.get(`/documents/${documentId}/status`);
      latestDocumentStatus = await response.json();
      return latestDocumentStatus.status;
    }, {
      timeout: 16 * 60 * 1000,
      intervals: [2_000, 5_000, 10_000],
      message: `Document failed to become ready`,
    }).toBe('ready');

    const profile = await json(await api.get(`/candidates/${candidateId}/profile`), 200);
    const parsed = await json(await api.get(`/documents/${documentId}/parse`), 200);
    expect(profile.extraction_model).toBe('deepseek-v4-flash');
    expect(parsed.sections.length).toBeGreaterThan(0);

    let targetMatch = null;
    await expect.poll(async () => {
      const mappingResponse = await api.post(`/candidates/${candidateId}/smart-match`, { data: {} });
      const mapping = await mappingResponse.json();
      expect(mappingResponse.status(), JSON.stringify(mapping)).toBe(202);
      targetMatch = mapping.matches.find((item) => item.vacancy_id === vacancyId) || null;
      return targetMatch?.status || 'missing';
    }, {
      timeout: 20 * 60 * 1000,
      intervals: [5_000, 10_000, 20_000],
      message: 'Comprehensive screening did not finish',
    }).toMatch(/^(completed|manual_review)$/);

    const run = await json(await api.get(`/screening-runs/${targetMatch.run_id}`), 200);
    expect(run.evaluator_provider).toBe('agno');
    expect(run.evaluator_model).toBe('deepseek-v4-flash');
    expect(run.orchestrator_version).toBeTruthy();
    expect(run.evidence_critic.status).toMatch(/^(passed|revision_applied|manual_review_required)$/);
    expect(run.recruiter_summary?.schema_version).toBe('recruiter-summary-v1');
    expect(new Set(run.criteria.map((item) => item.specialist_name))).toEqual(new Set([
      'skill_evaluator',
      'experience_evaluator',
      'education_evaluator',
      'achievement_evaluator',
      'domain_evaluator',
    ]));
    expect(run.orchestration_details.career_consistency.specialist_name).toBe('career_consistency_evaluator');
    expect(run.orchestration_details.career_consistency.affects_score).toBe(false);
    expect(run.orchestration_details.career_consistency.affects_recommendation).toBe(false);
    expect(run.criteria.flatMap((item) => item.evidence).length).toBeGreaterThan(0);

    await page.reload();
    await page.getByRole('button', { name: 'Kandidat', exact: true }).click();
    const candidateRow = page.locator('.candidate-table button').filter({ hasText: /Aditya/i }).first();
    await expect(candidateRow).toBeVisible({ timeout: 30_000 });
    await candidateRow.click();
    await expect(page.getByRole('heading', { name: 'Alur Analisis AI' })).toBeVisible();
    const historyRun = page.locator('.history-list button').filter({ hasText: JOB_TITLE });
    await expect(historyRun).toBeVisible({ timeout: 30_000 });
    await historyRun.click();
    await page.locator('.workflow-disclosure > summary').click();
    for (const label of ['Keahlian', 'Pengalaman relevan', 'Pendidikan', 'Dampak dan pencapaian', 'Domain bisnis', 'Konsistensi karier']) {
      await expect(page.getByText(label, { exact: true })).toBeVisible();
    }
    await expect(page.getByText('RAG Engine', { exact: true })).toBeVisible();
    await expect(page.getByText('Evidence Critic', { exact: true })).toBeVisible();
    await expect(page.getByText(/Jeda kerja tidak mengurangi skor atau rekomendasi/)).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Ringkasan recruiter' })).toBeVisible();

    await page.locator('.criteria-accordion details').first().locator('summary').click();
    await page.getByRole('button', { name: 'Koreksi penilaian' }).first().click();
    await page.locator('.correction-modal textarea').fill('Koreksi E2E recruiter berdasarkan pemeriksaan bukti CV.');
    await page.getByRole('button', { name: 'Simpan Koreksi' }).click();
    await expect(page.getByRole('heading', { name: 'Riwayat Koreksi HR' })).toBeVisible();

    await page.locator('.decision-form select').selectOption('shortlist');
    await page.locator('.decision-form textarea').fill('Kandidat memenuhi bukti utama dan dilanjutkan ke tahap wawancara teknis.');
    await page.getByRole('button', { name: 'Simpan Keputusan' }).click();
    await expect(page.locator('.saved-decision b')).toHaveText('Masuk shortlist');

    await page.screenshot({ path: 'test-results/recruiter-workflow-desktop.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    const overflow = await page.evaluate(() => (
      document.documentElement.scrollWidth - document.documentElement.clientWidth
    ));
    expect(overflow).toBeLessThanOrEqual(1);
    await expect(page.getByRole('heading', { name: 'Alur Analisis AI' })).toBeVisible();
    await page.screenshot({ path: 'test-results/recruiter-workflow-mobile.png', fullPage: false });
    expect(browserErrors).toEqual([]);
  } finally {
    if (candidateId) await api.delete(`/candidates/${candidateId}`);
    if (vacancyId) await api.delete(`/vacancies/${vacancyId}`);
    await apiContext.dispose();
  }
});
