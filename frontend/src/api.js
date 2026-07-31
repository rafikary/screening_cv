const baseHeaders = () => {
  const workspace = JSON.parse(localStorage.getItem('screening-workspace') || '{}');
  const headers = { 'X-Organization-Id': String(workspace.organizationId || 1) };
  if (workspace.userId) headers['X-User-Id'] = String(workspace.userId);
  return headers;
};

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
    throw new Error(message);
  }
  return data;
}

export const apiPaths = {
  health: () => api('/health'),
  vacancies: () => api('/vacancies?limit=100&offset=0'),
  vacancy: (id) => api(`/vacancies/${id}`),
  candidates: (query = '') => api(`/candidates?limit=100&offset=0${query ? `&search=${encodeURIComponent(query)}` : ''}`),
  candidate: (id) => api(`/candidates/${id}`),
  run: (id) => api(`/screening-runs/${id}`),
};
