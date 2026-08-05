const baseHeaders = () => {
  const workspace = JSON.parse(localStorage.getItem('screening-workspace') || '{}');
  const headers = { 'X-Organization-Id': String(workspace.organizationId || 1) };
  if (workspace.userId) headers['X-User-Id'] = String(workspace.userId);
  return headers;
};

export class ApiError extends Error {
  constructor(message, { status, code = null, detail = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  for (const [key, value] of Object.entries(baseHeaders())) headers.set(key, value);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api/v1${path}`, { ...options, headers });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === 'string'
      ? detail
      : detail?.message || data?.message || `Permintaan gagal (${response.status})`;
    throw new ApiError(message, {
      status: response.status,
      code: typeof detail === 'object' ? detail?.code || null : null,
      detail,
    });
  }
  return data;
}

export const apiPaths = {
  health: () => api('/health'),
  vacancies: () => api('/vacancies?limit=100&offset=0'),
  vacancy: (id) => api(`/vacancies/${id}`),
  candidates: (query = '') => api(`/candidates?limit=100&offset=0${query ? `&search=${encodeURIComponent(query)}` : ''}`),
  candidate: (id) => api(`/candidates/${id}`),
  updateCandidate: (id, payload) => api(`/candidates/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  }),
  deleteCandidate: (id) => api(`/candidates/${id}`, { method: 'DELETE' }),
  candidateProfile: (id) => api(`/candidates/${id}/profile`),
  candidateHistory: (id) => api(`/candidates/${id}/screenings?limit=50&offset=0`),
  smartMatch: (id) => api(`/candidates/${id}/smart-match`, {
    method: 'POST',
    body: JSON.stringify({}),
  }),
  document: (id) => api(`/documents/${id}`),
  documentStatus: (id) => api(`/documents/${id}/status`),
  parsedDocument: (id) => api(`/documents/${id}/parse`),
  run: (id) => api(`/screening-runs/${id}`),
  runEvidence: (id) => api(`/screening-runs/${id}/evidence`),
  runFeedback: (id) => api(`/screening-runs/${id}/feedback?limit=100&offset=0`),
};
