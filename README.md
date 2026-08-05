# Screening CV

Aplikasi web untuk membantu HR membuat posisi pekerjaan, mengunggah CV, dan melakukan screening kandidat berbasis evidence. Frontend menggunakan Vue 3 + Vite, backend menggunakan FastAPI modular monolith.

Phase 0 menyiapkan fondasi production path dengan PostgreSQL async melalui Supabase, Alembic, private Supabase Storage, typed settings, health checks, structured logging, dan test setup. Phase 1 menambahkan vacancy management terstruktur dan versioned. Phase 2 menambahkan candidate CRUD, private CV ingestion, document lifecycle, dan durable processing queue. Phase 3 menambahkan LlamaParse, normalisasi page-aware, structured CandidateProfile, quality scoring, dan manual review. Phase 4 menambahkan section-aware chunking, Chonkie, embedding Nemotron melalui OpenRouter, versioned Chroma indexing, dan re-index yang aman. Phase 5 menambahkan criterion-specific dense/keyword retrieval, result fusion, reranking, dan evidence contract yang terisolasi. Phase 6 menambahkan screening run durable, rule/semantic evaluation, Agno main orchestrator dan specialist agents, weighted score, confidence terpisah, evidence history immutable, retry, dan ranking. Endpoint legacy berbasis JSON tetap dipertahankan sementara agar frontend yang ada tetap kompatibel.

## Struktur

```text
.
├── backend/
│   ├── app/
│   │   ├── core/              # settings, database, storage, logging
│   │   ├── models/            # SQLAlchemy metadata dan model foundation
│   │   ├── modules/           # domain modules termasuk ingestion, retrieval, dan screening
│   │   └── utils/
│   ├── main.py                # compatibility entrypoint ke app.main
│   ├── alembic/               # migration PostgreSQL
│   ├── tests/                 # unit dan integration tests
│   ├── database.py            # compatibility store JSON legacy
│   ├── data/                  # data lokal legacy, bukan production source of truth
│   ├── alembic.ini
│   ├── pyproject.toml
│   └── .env.example
└── frontend/
    ├── src/
    ├── vite.config.js         # proxy /api ke backend
    └── package.json
```

## Menjalankan Lokal

Jalankan API, worker parsing, worker screening, dan frontend pada proses
terpisah. PostgreSQL Supabase, private Storage buckets, Llama Cloud, OpenAI,
OpenRouter, dan Chroma Cloud harus sudah dikonfigurasi sebelum workflow upload
CV sampai screening dijalankan.

1. Siapkan backend dan environment file.

   ```bash
   cd backend
   uv sync
   cp .env.example .env
   ```

   Isi `.env` dengan credential server-side. Untuk `DATABASE_URL`, salin nilai
   **Connect > Session pooler** dari Dashboard Supabase, lalu ubah scheme-nya
   menjadi `postgresql+asyncpg`. Jangan memakai endpoint direct
   `db.<project-ref>.supabase.co:5432` pada jaringan IPv4-only.

2. Pastikan bucket private berikut sudah dibuat di Supabase Storage:

   ```text
   candidate-cvs
   vacancy-documents
   processing-artifacts
   ```

3. Terapkan migration database. Perintah ini aman dijalankan berulang dan
   hanya menerapkan revision yang belum ada.

   ```bash
   uv run alembic upgrade head
   ```

4. Bootstrap workspace development. Seluruh endpoint v1 bersifat
   organization-scoped, sementara autentikasi dan management organization belum
   tersedia sebagai endpoint publik. Perintah ini idempoten dan menampilkan ID
   organization serta user yang harus dipakai oleh frontend.

   ```bash
   make bootstrap-workspace
   ```

   Default database kosong menghasilkan `organization_id=1` dan `user_id=1`,
   yang sesuai dengan workspace default frontend. Untuk memakai workspace lain,
   masukkan ID hasil perintah ini melalui tombol Workspace settings di frontend.

5. Di terminal pertama, jalankan API.

   ```bash
   cd backend
   uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```

6. Di terminal kedua, jalankan seluruh worker dalam Docker. Perintah ini
   menjalankan document worker (parsing, profile, chunking, embedding, dan
   indexing) serta screening worker. FastAPI tidak dijalankan di container.
   Docker Engine harus aktif, akun Anda harus dapat mengakses Docker daemon,
   dan Docker Compose/Buildx harus tersedia.

   ```bash
   docker compose up
   ```

   Compose membangun image worker secara otomatis hanya ketika image lokal
   belum tersedia. Source `backend/app` dipasang read-only ke container, jadi
   perubahan source digunakan ketika worker direstart tanpa rebuild. Untuk
   menjalankan di background gunakan
   `docker compose up -d`; gunakan `docker compose logs -f` untuk melihat log
   dan `docker compose down` untuk menghentikannya. Rebuild secara eksplisit
   dengan `docker compose up --build` hanya setelah `pyproject.toml`, `uv.lock`,
   atau `Dockerfile.workers` berubah.

7. Di terminal ketiga, jalankan frontend.

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

Frontend tersedia di `http://localhost:5173`, API di
`http://127.0.0.1:8000`, dan OpenAPI di `http://127.0.0.1:8000/docs`.
Vite mem-proxy request `/api` ke backend sehingga tidak perlu mengatur URL API
di frontend untuk development lokal.

### Cek Setelah Startup

Jalankan dari terminal lain setelah API aktif:

```bash
curl http://127.0.0.1:8000/api/v1/health
curl http://127.0.0.1:8000/api/v1/health/database
curl http://127.0.0.1:8000/api/v1/health/storage
```

Targetnya adalah `status: "ok"` untuk database dan Storage. Jika database
mengembalikan `error`, periksa bahwa `DATABASE_URL` memakai hostname pooler,
port `5432` untuk session mode, username `postgres.<project-ref>`, dan password
yang sudah URL-encoded bila mengandung karakter khusus. Jika Storage gagal,
periksa `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, serta nama dan akses private
ketiga bucket di atas. Jangan pernah menaruh service role key, OpenAI key, atau
credential provider lain pada environment frontend.

## Prasyarat

- Python 3.13 atau versi yang kompatibel dengan `backend/pyproject.toml`.
- Node.js dan npm untuk frontend.
- PostgreSQL Supabase untuk menjalankan health database dan migration online.
- `uv` direkomendasikan untuk setup backend berbasis lockfile.
- Llama Cloud API key untuk worker parsing Phase 3.
- OpenAI API key untuk structured CandidateProfile extraction dan model yang dijalankan oleh Agno screening agents. Fallback lokal hanya tersedia pada endpoint vacancy/legacy.
- OpenRouter API key untuk embedding `nvidia/nemotron-3-embed-1b:free`.
- Chroma Cloud tenant, database, dan API key untuk evidence indexing.

## Setup Backend

```bash
cd backend
uv sync
cp .env.example .env
```

Isi minimal environment untuk Phase 0:

```env
DATABASE_URL=postgresql+asyncpg://postgres.project_ref:password@aws-region.pooler.supabase.com:5432/postgres
SUPABASE_URL=https://project.supabase.co
SUPABASE_SERVICE_ROLE_KEY=server_only_key
LLAMA_CLOUD_API_KEY=server_only_llama_cloud_key
OPENAI_API_KEY=server_only_openai_key
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_MODE=auto
OPENROUTER_API_KEY=server_only_openrouter_key
CHROMA_API_KEY=server_only_chroma_key
CHROMA_TENANT=chroma_tenant
CHROMA_DATABASE=chroma_database
```

Service role key hanya boleh digunakan backend dan tidak boleh dikirim ke frontend atau dicommit. Bucket Storage harus private dan mengikuti nama berikut:

```text
candidate-cvs
vacancy-documents
processing-artifacts
```

### Konfigurasi OpenAI dan Agno

Candidate profile dan vacancy extraction menggunakan official OpenAI Python SDK
dengan Pydantic structured output. Screening menggunakan Agno dengan main
orchestrator serta Skill, Experience, Education, Achievement, Domain, dan
Career Consistency Evaluator sebagai specialist tools. `OPENAI_API_MODE=auto`
memakai Responses API untuk
`api.openai.com` dan Chat Completions structured output untuk gateway
OpenAI-compatible seperti Kagiro. Gunakan `responses` atau `chat_completions`
untuk memaksa salah satu transport jika gateway membutuhkannya. Default model
adalah `gpt-5.6-terra` dengan reasoning effort `low`; base URL, model, timeout,
retry, dan output-token limit dapat diubah melalui variable `OPENAI_*` di
`backend/.env`. `OPENAI_API_KEY` hanya boleh tersedia pada backend.

Setiap hasil screening baru mencatat `SCREENING_EVALUATOR_PROVIDER=agno`,
`SCREENING_ORCHESTRATOR_VERSION`, prompt version, model, specialist version,
serta evidence chunk yang dipakai. Main agent boleh menurunkan recommendation
atau meminta pemeriksaan manual, tetapi tidak dapat menaikkan recommendation
melewati guardrail score deterministik. HR tetap membuat keputusan akhir.

Candidate profile dan screening gagal secara eksplisit saat OpenAI tidak
terkonfigurasi atau mengembalikan output yang tidak valid. Vacancy extraction
dan endpoint compatibility mempertahankan fallback deterministik untuk menjaga
workflow dasar saat provider mengalami gangguan retryable. Health endpoint
compatibility `/api/health` melaporkan status melalui `openaiConfigured` tanpa
mengekspos credential.

Jalankan migration:

```bash
uv run alembic upgrade head
```

Jalankan backend dari folder `backend`:

```bash
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Backend menyediakan OpenAPI di `http://127.0.0.1:8000/docs`.

## Setup Frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend berjalan di `http://localhost:5173` dan mem-proxy `/api` ke backend port 8000.

### Alur Frontend Recruiter

Frontend memakai satu alur produksi agar HR tidak perlu memahami service
internal:

1. Buat dan publish lowongan, secara manual atau melalui extraction AI.
2. Upload satu CV tanpa mengisi nama, kontak, lokasi, atau posisi tujuan.
3. Document worker mengekstrak identitas dan profil, membentuk chunk, membuat
   embedding, lalu mengindeks evidence.
4. Smart Mapping membandingkan kandidat dengan seluruh lowongan aktif.
5. Screening worker menjalankan RAG, main Agno orchestrator, specialist Skill,
   Experience, Education, Achievement, Domain, dan Career Consistency, lalu
   Evidence Critic dan aggregator deterministik.
6. HR membaca ringkasan recruiter, evidence per kriteria, provenance model,
   keputusan, dan histori koreksi pada halaman kandidat yang sama.

Specialist yang tidak memiliki requirement terkait ditampilkan sebagai
`Tidak berlaku`, bukan dianggap gagal. Career Consistency hanya memberi catatan
kronologi karier; jeda kerja tidak mengurangi score/recommendation dan agent
tidak menilai culture fit. Nilai AI tidak menggantikan keputusan akhir HR.

## Phase 0 API

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Status aplikasi, database, dan Storage. |
| `GET` | `/api/v1/health/database` | PostgreSQL readiness check tanpa detail koneksi. |
| `GET` | `/api/v1/health/storage` | Supabase Storage readiness check tanpa credential. |

Saat `DATABASE_URL` atau konfigurasi Storage belum diisi, response akan menyatakan `not_configured` secara eksplisit. Ini berbeda dari koneksi yang gagal, yang dilaporkan sebagai `error`.

## Phase 1 Vacancy API

Semua endpoint vacancy memakai header wajib `X-Organization-Id`. `X-User-Id` opsional untuk mengisi actor pada audit log; autentikasi penuh tetap menjadi pekerjaan berikutnya.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `POST` | `/api/v1/vacancies` | Membuat vacancy draft. |
| `GET` | `/api/v1/vacancies` | List vacancy organization-scoped dengan `limit` dan `offset`. |
| `GET` | `/api/v1/vacancies/{id}` | Detail vacancy dan active requirement version. |
| `PATCH` | `/api/v1/vacancies/{id}` | Mengubah metadata vacancy atau archive. |
| `POST` | `/api/v1/vacancies/{id}/documents` | Upload PDF/DOCX ke bucket private `vacancy-documents`. |
| `POST` | `/api/v1/vacancies/{id}/extract-requirements` | Membuat draft requirement version dari description/source text. |
| `PUT` | `/api/v1/vacancies/{id}/requirements` | HR membuat versi requirement manual. |
| `POST` | `/api/v1/vacancies/{id}/publish` | Approve dan publish draft version. |
| `POST` | `/api/v1/vacancies/{id}/archive` | Archive vacancy tanpa menghapus histori. |

Requirement weights harus berada pada rentang `0..100`, total draft tidak boleh lebih dari `100`, dan total harus tepat `100` saat publish. Setiap extraction/manual edit membuat version baru; versi lama tidak ditimpa. Semua perubahan penting dicatat di `audit_logs`.

Phase 1 menyediakan extraction contract Pydantic dengan fallback deterministik saat OpenAI mengalami gangguan retryable. LlamaParse document parsing tetap dipisahkan untuk Phase 3; upload dokumen dan metadata Storage sudah tersedia di Phase 1.

## Phase 2 Candidate dan Document API

Semua endpoint berikut membutuhkan `X-Organization-Id`. `X-User-Id` tetap
opsional untuk actor audit sampai autentikasi penuh tersedia.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `POST` | `/api/v1/candidates` | Membuat kandidat; `display_name` boleh dikosongkan untuk alur upload-only. |
| `POST` | `/api/v1/candidates/intake` | Membuat kandidat dan mengunggah satu CV dalam satu request. |
| `GET` | `/api/v1/candidates` | List kandidat dengan pagination dan search. |
| `GET` | `/api/v1/candidates/{id}` | Detail kandidat beserta versi dokumen. |
| `PATCH` | `/api/v1/candidates/{id}` | Mengubah data kandidat. |
| `DELETE` | `/api/v1/candidates/{id}` | Soft archive kandidat dan membatalkan job aktif. |
| `POST` | `/api/v1/candidates/{id}/documents` | Validasi dan upload CV private. |
| `GET` | `/api/v1/documents/{id}` | Metadata dokumen tanpa private Storage path. |
| `GET` | `/api/v1/documents/{id}/status` | Status, progress, generation, dan attempts. |
| `POST` | `/api/v1/documents/{id}/reprocess` | Membuat processing generation baru secara idempotent. |
| `DELETE` | `/api/v1/documents/{id}` | Membatalkan job, menghapus object/parse/profile, dan mempertahankan audit metadata. |

CV dibatasi `15 MiB` secara default. Backend membaca upload bertahap, menghitung
SHA-256, lalu memverifikasi extension, MIME, dan signature PDF atau struktur
DOCX. Duplicate pada organisasi dan kandidat yang sama mengembalikan record
existing tanpa upload atau job tambahan. File disimpan pada bucket private
`candidate-cvs` dengan path terisolasi per organisasi dan kandidat.

Frontend memakai endpoint `intake` agar HR cukup memilih satu file. Jika upload
ke private Storage gagal setelah record sementara dibuat, backend melakukan
soft-archive sebagai kompensasi sehingga kandidat kosong tidak muncul di pool.

Processing job disimpan secara durable di PostgreSQL dengan generation,
attempts, exponential retry, lease expiry, serta row claiming menggunakan
`FOR UPDATE SKIP LOCKED`. Phase 2 hanya mengantrekan file; worker Phase 3
mengonsumsi antrean tersebut.

## Phase 3 Parsing dan CandidateProfile

Worker mengambil CV dari private Storage, mengirim bytes ke LlamaParse,
menormalisasi Markdown per halaman, mendeteksi section Indonesia/Inggris, lalu
mengirim input yang sudah membuang contact/protected-trait fields ke OpenAI
Responses API structured output. Bukti skill dan pengalaman wajib cocok secara verbatim
dengan halaman parse. Durasi pengalaman dihitung ulang dari tanggal eksplisit
dan bulan overlap hanya dihitung sekali.

Nama, email, nomor telepon, dan lokasi berlabel diekstrak secara lokal dari
hasil parser. Data kontak tidak dikirim ke model extraction. Nilai tersebut
mengisi field kandidat yang masih kosong dan hanya mengganti nama sementara
`Kandidat sedang diproses`, sehingga perubahan manual HR tidak tertimpa saat
reprocess.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `GET` | `/api/v1/documents/{id}/parse` | Parse terbaru atau `?generation=N`, tanpa artifact path/provider job ID. |
| `GET` | `/api/v1/candidates/{id}/profile` | Profil terbaru; dapat difilter dengan `document_id` dan `generation`. |

Jalankan satu job untuk smoke test:

```bash
cd backend
uv run python -m app.modules.parsing.worker --once
```

Jalankan worker kontinu pada proses terpisah:

```bash
uv run python -m app.modules.parsing.worker
```

State dokumen bergerak melalui `queued`, `downloading`, `parsing`,
`normalizing`, dan `extracting`. Hasil berkualitas rendah berakhir sebagai
`manual_review`; hasil valid diteruskan ke Phase 4 sebelum menjadi `ready`.
Worker memperpanjang lease saat provider masih
memproses, menggunakan retry exponential untuk kegagalan sementara, dan
menyimpan parse/profile immutable per processing generation. Normalized artifact
disimpan pada bucket private `processing-artifacts` dan ikut dihapus saat
dokumen dihapus. Metadata parse mencatat latency download, parser, normalisasi,
ekstraksi, dan total processing tanpa mengirim isi CV ke monitoring/log.

## Phase 4 Chunking, Embeddings, dan Indexing

Worker yang sama melanjutkan profil valid melalui state `chunking`, `embedding`,
dan `indexing`. Chunk pengalaman kerja mempertahankan role, company, dates,
description, dan source evidence sebagai satu unit. Skills dikelompokkan per
halaman sumber; section lain seperti summary, projects, education, dan
certifications dipertahankan sebagai unit semantik. Chonkie RecursiveChunker
hanya dipakai ketika sebuah section melewati batas konfigurasi, bukan untuk
memotong seluruh CV dengan fixed window.

PostgreSQL menyimpan `document_indexes` dan `document_chunks` sebagai metadata
kanonis. Vector tidak disimpan di PostgreSQL. Chroma menyimpan content chunk,
embedding, dan metadata filter `organization_id`, `candidate_id`, `document_id`,
generation, serta index version. Personal-information section tidak diindeks;
contact dan protected-trait lines dibuang atau disamarkan sebelum chunk masuk
OpenRouter dan Chroma. Isi CV tidak ditulis ke log atau monitoring.

OpenRouter `input_type` bersifat capability-specific. Route Nemotron MVP saat
ini memakai `EMBEDDING_INPUT_TYPE_ENABLED=false`; aktifkan hanya untuk model
yang sudah diuji menerima `search_document` dan `search_query`. Dokumen dan
query harus selalu memakai konfigurasi yang sama agar vector tetap kompatibel.

Vector ID bersifat deterministik. Retry memeriksa ID yang sudah ada di Chroma
sebelum meminta embedding ulang, lalu melakukan idempotent upsert. Indeks baru
hanya menjadi active setelah semua ID tervalidasi. Indeks active sebelumnya
menjadi `superseded` dan tetap tersedia sebagai rollback sampai cleanup
retention dijalankan.

Preview re-index tanpa memanggil OpenRouter atau Chroma:

```bash
cd backend
uv run python -m app.modules.indexing.reindex \
  --organization-id 1 --document-id 10 --dry-run
```

Bangun dan aktifkan index version baru dari persisted parse/profile:

```bash
uv run python -m app.modules.indexing.reindex \
  --organization-id 1 --document-id 10
```

`--generation`, `--embedding-model`, `--chunking-version`, dan
`--collection-name` dapat digunakan untuk re-index terkontrol. Dokumen
`manual_review` ditolak sampai hasilnya ditinjau. Penghapusan dokumen menghapus
vector Chroma sebelum artefak private dan record evidence kanonis; kegagalan
vector cleanup menghentikan deletion dan menyimpan failure code yang aman.

## Phase 5 Retrieval dan Reranking

Phase 5 mengambil evidence secara terpisah untuk setiap requirement pada versi
aktif vacancy. Query embedding dibuat secara batch tetapi tetap berupa vector
terpisah per criterion. Dense search di Chroma selalu memakai filter
`organization_id`, `candidate_id`, `document_id`, generation, dan active index.
Setiap hit diverifikasi ulang terhadap chunk kanonik PostgreSQL sebelum teks
evidence boleh dikembalikan.

Exact/keyword retrieval memakai BM25-style ranking pada chunk yang sudah
terscope, lalu hasil dense dan keyword dideduplikasi dengan reciprocal rank
fusion dan direrank secara deterministik. Requirement tanpa evidence yang
melewati threshold dikembalikan sebagai `not_found`; backend tidak memperluas
pencarian ke kandidat atau dokumen lain.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `POST` | `/api/v1/vacancies/{vacancy_id}/candidates/{candidate_id}/evidence` | Mengambil evidence untuk requirement aktif dan `document_id` yang dipilih. |

Contoh request:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/vacancies/1/candidates/5/evidence \
  -H 'Content-Type: application/json' \
  -H 'X-Organization-Id: 2' \
  -d '{"document_id":10,"requirement_ids":[30,31],"top_k":5}'
```

`document_id` wajib dan harus berstatus `ready`. `requirement_ids` opsional;
jika tidak diberikan, seluruh requirement pada versi published aktif diproses.
Response membawa page range, section, source text, dense/keyword/fusion/reranker
score, evidence strength, serta seluruh retrieval version. Collection name,
vector ID, content hash, private path, dan provider error mentah tidak diekspos.

## Phase 6 Screening Engine

Screening dibuat secara asynchronous terhadap vacancy published dan pasangan
`candidate_id`/`document_id` yang eksplisit. Saat enqueue, backend menyimpan
snapshot requirement version, profile, document generation, index, embedding,
retrieval, rule, scoring, confidence, prompt, provider, dan model. Worker tetap
memakai snapshot tersebut ketika requirement atau index baru diaktifkan selama
run menunggu di antrean.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `POST` | `/api/v1/vacancies/{vacancy_id}/screenings` | Mengantrekan satu atau beberapa kandidat dan mengembalikan `202`. |
| `GET` | `/api/v1/screening-runs/{run_id}` | Status, provenance, score, confidence, criterion, dan evidence run. |
| `POST` | `/api/v1/screening-runs/{run_id}/retry` | Membuat run baru yang terhubung ke run failed/manual-review lama. |
| `GET` | `/api/v1/screening-runs/{run_id}/evidence` | Evidence breakdown immutable per criterion. |
| `GET` | `/api/v1/vacancies/{vacancy_id}/ranking` | Ranking latest compatible terminal run per kandidat. |
| `GET` | `/api/v1/candidates/{candidate_id}/screenings` | Histori run kandidat dengan pagination. |
| `POST` | `/api/v1/candidates/{candidate_id}/smart-match` | Idempotently membandingkan CV terbaru dengan seluruh posisi published dan memilih hasil terbaik. |

Contoh enqueue:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/vacancies/1/screenings \
  -H 'Content-Type: application/json' \
  -H 'X-Organization-Id: 2' \
  -H 'X-User-Id: 7' \
  -d '{"candidates":[{"candidate_id":5,"document_id":10}],"evidence_top_k":5}'
```

Jalankan worker sekali untuk smoke test atau secara kontinu pada proses terpisah:

```bash
cd backend
uv run python -m app.modules.screening.worker --once
uv run python -m app.modules.screening.worker
```

Screening worker menjalankan main Agno orchestrator. Untuk criterion `skill`,
`experience`, `education`, `achievement`, atau `domain_knowledge`, orchestrator
memanggil specialist terkait sebagai tool menggunakan evidence hasil retrieval
yang dibatasi.
Education Evaluator menilai pendidikan formal bersama sertifikasi, proyek,
pelatihan, dan pengalaman profesional ekuivalen. Achievement Evaluator hanya
mengakui dampak yang tertulis dan membedakan tanggung jawab umum dari dampak
terukur. Domain Evaluator mengenali proses bisnis yang secara konsep setara
dengan ERP meskipun CV tidak menyebut kata ERP. Career Consistency Evaluator
dijalankan sekali sebagai advisory terpisah memakai bounded work-history
evidence; gap selalu netral dan advisory secara eksplisit tidak memengaruhi
score maupun recommendation. Requirement type yang specialist-nya belum
tersedia diarahkan ke `manual_review` tanpa mengubah histori run lama.

Setelah seluruh specialist penilaian selesai, `EvidenceCriticAgent` memeriksa
kesesuaian score dan evidence, klaim yang tidak didukung, perhitungan durasi,
relevansi atau penggunaan evidence berulang, perlakuan missing information, dan
must-have yang terlewat. Temuan dikembalikan sekali ke specialist terkait untuk
direvisi. Temuan yang tetap belum terselesaikan memaksa `manual_review`; critic
tidak boleh memberi score baru atau menaikkan rating. Requirement culture fit,
personality fit, dan cultural alignment ditolak. Gunakan perilaku yang dapat
dibuktikan seperti ownership delivery atau komunikasi stakeholder, dan biarkan
hasil `unknown` bila CV tidak memuat bukti.

Smoke test keenam specialist dan Evidence Critic dengan evidence sintetis:

```bash
cd backend
uv run python -m scripts.smoke_agno_screening
```

Rule, dense semantic score, dan evaluator GPT menghasilkan sub-score criterion.
Final score tidak ditentukan oleh LLM: backend mengelompokkan criterion ke
dimensi role dan menghitung `competitiveness_score` secara deterministik. Profil
Fullstack memakai Skills 30%, Experience 30%, Architecture 15%, Achievement
10%, Domain 10%, dan Education 5%; Project Manager dan ML Engineer memakai
profil tersendiri. Bobot requirement hasil extraction hanya membagi bobot di
dalam dimensi, sehingga model tidak dapat menjadikan pendidikan lebih dominan
daripada pengalaman. `final_score` tetap menjadi alias kompatibilitas untuk
`competitiveness_score`.

Semua requirement bertipe `skill` bersifat opsional, termasuk pada lowongan
lama yang sebelumnya tersimpan sebagai required. Skill dengan bukti di CV
menjadi bonus pada `competitiveness_score`; skill yang tidak ditemukan tidak
menurunkan score, confidence, eligibility, recruiter gaps, atau pertanyaan
wawancara. Requirement non-skill seperti pengalaman minimum, lisensi,
ketersediaan, atau lokasi tetap dapat ditandai sebagai must-have.

Criterion tanpa evidence selalu `not_found` dan bernilai nol,
meskipun structured profile menyebut skill tersebut. Positive/partial result
wajib memiliki evidence. Agent tidak menghasilkan angka 0-100 langsung. Setiap
specialist memilih `rubric_rating` yang stabil (`0` tanpa bukti, `1` sangat
lemah, `2` sebagian memenuhi, `3` memenuhi, `4` melebihi, `5` sangat kuat dan
relevan), lalu backend memetakannya secara deterministik menjadi
`0/25/50/75/90/100`. Setiap criterion mengekspos requirement, dimensi score,
bobot konfigurasi dan efektif, rating, score, confidence, reason,
`missing_information`, serta evidence dengan halaman,
section, `evidence_type`, strength, dan kutipan CV. Confidence dihitung
independen dari score memakai evidence coverage, evidence quality, date clarity,
consistency, impact clarity, dan information completeness. Rincian keenam faktor
tersedia pada `confidence_details`.
Contradiction atau confidence yang terlalu rendah menghasilkan `manual_review`.
Recommendation adalah bantuan AI, bukan keputusan HR dan tidak melakukan reject
otomatis.

Kelayakan minimum juga dipisahkan dari daya saing. Response menampilkan
`eligibility_status`, jumlah `must_have_met`/`must_have_total`,
`critical_missing`, dan `unclear_requirements`. Kandidat yang kuat dapat tetap
memerlukan pemeriksaan administratif; status `not_eligible` bukan keputusan
reject dan tidak menggantikan keputusan HR.

Response run terminal juga menyediakan `recruiter_summary`: ringkasan kandidat,
score per kategori, strong matches beserta evidence, gaps, unknowns, pertanyaan
wawancara, dan penjelasan keputusan. Kutipan berasal dari canonical screening
evidence sehingga otomatis menjadi `null` bila CV telah dihapus atau evidence
direduksi.

Smart mapping hanya dapat dimulai setelah CV berstatus `ready`. Pemanggilan
ulang tidak membuat run duplikat untuk snapshot dokumen, requirement version,
dan scoring version yang sama. Posisi terbaik dipilih dari run terminal
berdasarkan competitiveness score, lalu confidence sebagai tie breaker. Response juga
menyertakan progres seluruh posisi agar frontend dapat menjelaskan prosesnya.

Run terminal tidak ditimpa. Retry transient memakai exponential backoff dan
lease heartbeat; retry manual membuat record baru dengan `retry_of_run_id`.
Penghapusan CV menghapus quote dan chunk reference dari evidence tersimpan,
membatalkan run aktif, dan mengecualikan run tersebut dari ranking sambil
mempertahankan score/version metadata non-personal untuk audit.

## Phase 7 HR Review dan Feedback

Phase 7 menambahkan review board, keputusan manusia append-only, correction
feedback, dan evaluation export. AI recommendation tidak pernah menjadi
keputusan HR secara otomatis.

| Method | Endpoint | Fungsi |
| --- | --- | --- |
| `GET` | `/api/v1/vacancies/{vacancy_id}/review-board` | Membandingkan latest compatible screening run per kandidat. |
| `POST` | `/api/v1/screening-runs/{run_id}/decision` | Mencatat shortlist, hold, interview, atau reject tanpa menimpa histori. |
| `POST` | `/api/v1/screening-runs/{run_id}/feedback` | Mencatat extraction/match/evidence/score/ranking correction. |
| `GET` | `/api/v1/screening-runs/{run_id}/feedback` | Membaca histori feedback append-only. |
| `GET` | `/api/v1/vacancies/{vacancy_id}/evaluation-export` | Mengekspor label evaluasi JSON yang dipseudonimkan. |

Decision, feedback, dan export membutuhkan `X-User-Id` milik user aktif dalam
organisasi yang sama. Feedback match/score/evidence memverifikasi
`original_value` terhadap snapshot screening, sedangkan ranking correction
divalidasi terhadap latest compatible ranking. Extraction correction dibatasi
ke field profesional. Correction tidak langsung menulis ulang CandidateProfile,
criterion result, evidence, score, atau ranking.

Evaluation export membutuhkan server-only `EVALUATION_EXPORT_HMAC_KEY`. Export
tidak membawa nama/contact kandidat, file/document/chunk ID, page quote, maupun
raw CV text. Penghapusan source CV ikut menyamarkan decision rationale, nilai,
dan comment feedback terkait sambil mempertahankan metadata audit non-personal.
Aksi decision, feedback, dan export dicatat pada `audit_logs`.

## Endpoint Legacy Frontend

Endpoint berikut masih tersedia selama migrasi domain dilakukan bertahap:

```text
GET    /api/health
GET    /api/jobs
POST   /api/jobs
DELETE /api/jobs?id=<job_id>
GET    /api/candidates
DELETE /api/candidates?id=<candidate_id>
POST   /api/screen
POST   /api/screen-global
```

Data endpoint legacy masih ditulis ke `backend/data/*.json`. PostgreSQL Supabase adalah source of truth untuk modul baru dan production path.

## Verifikasi

```bash
cd backend
uv run pytest
uv run mypy app
uv run ruff check --select E4,E7,E9,F app tests
uv run ruff check app/modules/parsing app/models/parsing.py tests/test_parsing.py
uv run ruff check app/modules/chunking app/modules/embeddings app/modules/indexing app/models/indexing.py tests/test_indexing.py
uv run ruff check app/modules/retrieval tests/test_retrieval.py
uv run ruff check app/modules/screening app/models/screening.py tests/test_screening.py
uv run python -m compileall -q app alembic tests database.py
DATABASE_URL=postgresql+asyncpg://user:pass@localhost/db uv run alembic upgrade head --sql
```

Perintah `alembic upgrade head --sql` memverifikasi SQL migration tanpa koneksi. Untuk verifikasi online, gunakan `DATABASE_URL` Supabase yang valid lalu jalankan `uv run alembic upgrade head`.

Frontend:

```bash
cd frontend
npm test
npm run build
```

E2E browser memakai backend lokal, dua worker Docker, provider yang telah
dikonfigurasi, dan Chromium Playwright. Test membuat lowongan serta kandidat
sintetis, menjalankan upload sampai feedback/decision HR, mengambil screenshot
desktop dan mobile, lalu membersihkan data kandidat dan mengarsipkan lowongan
test.

```bash
cd frontend
npx playwright install chromium
npm run test:e2e
```

## Batasan Phase 6

Endpoint Nemotron gratis adalah provider MVP dan belum boleh menjadi
ketergantungan production permanen tanpa fallback yang sudah diuji. Keputusan,
koreksi, dan feedback HR merupakan Phase 7. Benchmark retrieval dan screening
Indonesia/campuran bahasa membutuhkan dataset internal yang disanitasi;
implementasi ini tidak mengklaim accuracy, precision, recall, atau fairness
tanpa evaluasi tersebut.
