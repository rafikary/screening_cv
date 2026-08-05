const EVIDENCE_TYPE_LABELS = {
  skill: 'Keahlian',
  skills: 'Keahlian',
  experience: 'Pengalaman',
  education: 'Pendidikan',
  project: 'Proyek',
  certification: 'Sertifikasi',
};

function titleCase(value) {
  return value.trim().replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

function formatEvidenceNarrative(content) {
  const header = content.match(/^evidence type\s*:\s*([^-\n]+?)\s+-\s+([\s\S]+)$/i);
  if (!header) return null;

  const entries = [];
  const pattern = /(?:^|\s+-\s+)([^,\n]{1,80}),\s*evidence level\s*:\s*(\d+)\s*:\s*([\s\S]*?)(?=\s+-\s+[^,\n]{1,80},\s*evidence level\s*:|$)/gi;
  let match = pattern.exec(header[2].trim());
  while (match) {
    const [, subject, level, detail] = match;
    entries.push([
      `- **${titleCase(subject)}**`,
      `  - Level bukti: ${level}`,
      `  - ${detail.trim()}`,
    ].join('\n'));
    match = pattern.exec(header[2].trim());
  }

  if (!entries.length) return null;
  const type = header[1].trim().toLowerCase();
  const typeLabel = EVIDENCE_TYPE_LABELS[type] || titleCase(type);
  return [`- **Jenis bukti:** ${typeLabel}`, ...entries].join('\n');
}

function restoreFlattenedResume(content) {
  const hasInlineStructure = content.includes('---')
    || content.includes('##')
    || ((content.match(/\*\*[^*\n]{2,100}\*\*/g) || []).length >= 2
      && /\s\*\s+[A-Z]/.test(content));
  if (!hasInlineStructure || content.includes('\n')) return content;

  return content
    .replace(/\s*---+\s*/g, '\n\n')
    .replace(
      /\s*(#{2,6}\s+[A-Z][A-Z &/]{2,})(?=\s+\*\*|\s*$)/g,
      '\n\n$1\n',
    )
    .replace(/(?:^|\s)(\*\*[^*\n]{2,100}\*\*)(?=\s+\S)/g, '\n- $1')
    .replace(/\s+\*\s+(?=[A-Z])/g, '\n  - ')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

export function formatAnalysisMarkdown(value) {
  const content = String(value ?? '').replace(/\r\n?/g, '\n').trim();
  if (!content) return '';

  return formatEvidenceNarrative(content) || restoreFlattenedResume(content);
}
