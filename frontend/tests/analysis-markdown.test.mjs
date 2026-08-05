import assert from 'node:assert/strict';
import test from 'node:test';

import { formatAnalysisMarkdown } from '../src/analysis-markdown.js';

test('formats compact agent evidence into a nested, scannable list', () => {
  const formatted = formatAnalysisMarkdown(
    'Evidence type: skills - go, evidence level: 2: Intermediate in Go - react, evidence level: 3: Used React in production',
  );

  assert.equal(
    formatted,
    [
      '- **Jenis bukti:** Keahlian',
      '- **Go**',
      '  - Level bukti: 2',
      '  - Intermediate in Go',
      '- **React**',
      '  - Level bukti: 3',
      '  - Used React in production',
    ].join('\n'),
  );
});

test('restores headings and bullets from flattened resume markdown', () => {
  const formatted = formatAnalysisMarkdown(
    '--- **SMK Telkom Sidoarjo** Sidoarjo, East Java ## PROJECT EXPERIENCES --- **CreatorHub** Fullstack Developer * Built the user interface. * Built the API.',
  );

  assert.match(formatted, /- \*\*SMK Telkom Sidoarjo\*\*/);
  assert.match(formatted, /## PROJECT EXPERIENCES/);
  assert.match(formatted, /- \*\*CreatorHub\*\*/);
  assert.match(formatted, /  - Built the user interface\./);
  assert.match(formatted, /  - Built the API\./);
});

test('keeps already structured markdown intact', () => {
  const content = '## Ringkasan\n\n- Python\n- FastAPI';

  assert.equal(formatAnalysisMarkdown(content), content);
});
