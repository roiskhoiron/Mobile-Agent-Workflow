# mobiledev-agent-workflow

Tim agen AI untuk mengerjakan tiket di proyek mobile (native iOS/Android, KMP): dari cek tiket, menulis kode, uji di device, build, sampai PR/MR dan rilis. Spec workflow (`agents/`, `skills/`) bisa dijalankan dua cara:

| Cara | Untuk apa | Bergantung pada |
| --- | --- | --- |
| **Runtime sendiri** (`agent`, `src/agent`) — **agentic-1.0** | Menjalankan flow tanpa harness agen: loop, tool, pagar, dan gate milik repo ini | Hanya API model lewat `ModelPort` (Anthropic sekarang; provider bisa diganti) |
| **Harness coding agent** (`adapters/claude-code/`, opsional) | Memakai spec sebagai skill di Claude Code, Codex, Gemini CLI, Cursor, OpenCode + Orca | Harness yang dipilih |

**Pernyataan dependensi:** model bisa diganti (satu adapter + satu baris config), harness dimiliki repo ini. Kode di `src/` tidak mengimpor Claude Code atau framework agen mana pun (dicek `lint-imports`).

### Mulai cepat: runtime

```bash
pip install -e ".[dev,anthropic]"
agent validate-config                 # spec + config/runtime.yaml cocok?
# demo dry-run tanpa API key (model scripted):
agent run --flow develop-tiket --ticket DEMO-1 --provider scripted --tickets-dir examples/tickets
agent approve <gate_id> --by <nama>   # gate dicetak oleh run
agent resume <run_id> --provider scripted --tickets-dir examples/tickets
agent logs <run_id> --provider scripted
# model sungguhan: export ANTHROPIC_API_KEY=... ; tulis sungguhan: --apply (tetap lewat gate)
```

Semua yang menulis berjalan **dry-run** kecuali `--apply`. Penjelasan lengkap: [docs/runtime.md](docs/runtime.md). Yang belum ada: [docs/known-gaps.md](docs/known-gaps.md).

### Mulai cepat: harness coding agent

Dilengkapi pagar keamanan (`guard.sh`) dan pembersihan disk otomatis.

**Coding agent bebas dipilih.** `install.sh` menanyakan agen mana yang dipasangi (satu, beberapa, atau semua) dan scope-nya: **global** (semua project di komputer ini) atau **project** (satu project saja). Fitur penuh (mode `--tim` dengan teammate) tetap paling lengkap di Claude Code; di agen lain `--tim` jatuh ke solo. Detail: [Pasang](docs/pasang.md#pilih-coding-agent-dan-scope).

**Platform tiket dan platform dokumentasi dicatat per project.** Saat perintah pertama di sebuah project, agen bertanya dua hal lalu menyimpannya di memory project:

| Pilihan | Opsi | Tanpa jawaban lain |
| --- | --- | --- |
| Platform tiket (papan kanban) | GitHub Projects, Jira, GitLab Issue Board, tanpa platform | **GitHub Projects** |
| Platform dokumentasi (tempat laporan) | folder `docs/` di repo, Claude Docs, Confluence, Notion | **folder `docs/`** (Markdown + Mermaid) |

Dengan folder `docs/`, rencana dan laporan uji tiket masuk PR/MR yang sama dengan kodenya (`docs/tickets/<KODE>/`), jadi ikut direview. Acuan UI adalah **prototipe per state + halaman handover + token hasil bangun**, bukan gambar mockup. Detail: [Platform tiket & dokumentasi](docs/alur-kerja.md#platform-tiket).

Status: spec + harness **v1 terpasang**; runtime **agentic-1.0** (dry-run dan model scripted teruji, Anthropic diuji offline).

## Daftar isi
1. [Mulai cepat](#mulai-cepat) dan [istilah penting](#istilah-penting) (di halaman ini)
1. [Runtime agentic](docs/runtime.md): arsitektur DDD, cara menjalankan, model izin, alur gate, cara menambah peran/tool/adapter; [peta konteks](docs/context-map.md), [glosarium](docs/glossary.md), [known gaps](docs/known-gaps.md), [rencana migrasi](docs/agentic-migration-plan.md)
2. [Alur kerja + papan kanban](docs/alur-kerja.md): `/validate-tiket`, `/develop-tiket` (semua flag), `/rilis-tiket`, `/branch-manager`, `/audit-issue`
3. [Tim agen](docs/tim-agen.md): peran, nama, model
4. [Pagar keamanan](docs/pagar-keamanan.md): yang diblokir guard, kapan agen berhenti dan bertanya
5. [Alat (tools) + MCP](docs/alat.md): skrip `bin/`, alat device, skill pendukung, MCP, pembersihan otomatis
6. [Pasang di komputer lain](docs/pasang.md)
7. [Masalah umum](docs/masalah-umum.md)
8. [Isi repo](#isi-repo) dan [merawat dokumen](#merawat-dokumen-ini) (di halaman ini)

## Mulai cepat

Ketik perintah ini di coding agent-mu (di Claude Code: `/nama-perintah`; agen lain memanggil skill dengan caranya sendiri), di dalam terminal Orca:

| Perintah | Gunanya | Jalankan dari |
| --- | --- | --- |
| `/validate-tiket KODE... [--solo\|--tim]` | Cek tiket layak dikerjakan; bug direproduksi di device. `--tim`: dibagi ke PdM, Product Designer, Contract Runner, HoE, PjM (+ Spesialis eskalasi). Hasil: laporan bergambar + komentar tiket | mana saja |
| `/develop-tiket KODE... [--solo\|--tim] [--batch\|--separate] [--uat]` | Rencana, kode (TDD), review, uji di device, build, PR/MR, komentar tiket, tiket ke Ready To Review | workspace domain |
| `/rilis-tiket KODE...` | Tindak lanjut feedback QA per tiket: kembalikan ke Todo, build variant lain (Beta/Prod), atau audit + merge PR tiket | root project atau domain |
| `/branch-manager --rilis KODE` | Rilis per versi: tracing perubahan ke tiket/PR/programmer, regresi penuh di build beta, laporan rilis, PR rilis, build live + smoke live, tag setelah PR rilis di-merge manusia | root project atau domain |
| `/audit-issue "teks" [--solo\|--tim] [lampiran...]` | Telusuri keluhan yang belum jadi tiket, **hanya-baca**. Hasil: laporan + saran tiket | mana saja |

Contoh (kode Jira; di GitHub/GitLab mis. `GH-42` / `GL-42`):
```text
/validate-tiket PROJ-1234
/develop-tiket PROJ-1234 PROJ-1240 --tim
/develop-tiket PROJ-1300 --solo --separate
/audit-issue "chat tidak muncul notifikasi di iOS 18" --solo
/rilis-tiket PROJ-1234
/branch-manager --rilis PROJ-1400
```

Semua flag dan alur tiap perintah: [docs/alur-kerja.md](docs/alur-kerja.md).

## Istilah penting

| Istilah | Penjelasan sederhana |
| --- | --- |
| **SPV** | Agen "mandor": membaca tiket, membagi tugas, memutuskan tiket selesai |
| **Workspace domain** | Workspace Orca yang kamu buka untuk kerja kode (mis. "Manager", "BAA"). Root project hanya untuk audit, tanya, dan rilis |
| **Worktree tiket** | Salinan kerja repo khusus satu tiket, folder `<repo>-<nomor>` di sebelah checkout domain. Dihapus otomatis setelah Ready To Review bila bersih dan sudah di-push |
| **Branch batch** | Branch lokal tempat semua tiket `--batch` digabung untuk satu build. Tidak pernah di-push |
| **Titik tunggu** | Di `--batch`, build dan QA ulang menunggu semua tiket siap, lalu jalan sekali |
| **Guard** | Hook yang memblokir perintah berbahaya sebelum dijalankan |
| **Platform tiket** | Tempat tiket dan kolom statusnya: Jira, GitHub Projects, GitLab Issue Board, atau tanpa platform. Dipilih per project, ditanyakan agen di awal |
| **KODE** | Kode tiket sesuai platform, mis. `PROJ-1234` (Jira), `GH-42` (GitHub issue #42), `GL-42` (GitLab issue #42) |
| **Platform dokumentasi** | Tempat laporan bergambar (validasi, rencana, uji, audit, rilis). Default folder `docs/` di repo; bisa Claude Docs, Confluence, Notion. Link laporan ditaruh di baris pertama komentar tiket |
| **Prototipe / handover / token** | Acuan desain UI: alamat tiap state prototipe (`...?state=gagal`), halaman handover (perilaku, catatan per platform), dan token warna/ukuran hasil bangun Style Dictionary |
| **Downstream / upstream** | `origin` = fork kita (boleh push branch); `upstream` = repo utama (hanya lewat MR) |
| **TC / AC** | Test case / acceptance criteria tiket. Hasil TC: Lulus, Gagal, atau Tertahan (dengan alasan) |

## Isi repo

| Folder | Isi |
| --- | --- |
| `skills/<perintah>/SKILL.md` | Langkah tiap perintah (`/validate-tiket`, `/develop-tiket`, `/rilis-tiket`, `/branch-manager`, `/audit-issue`) |
| `skills/_shared/` | Aturan bersama: `rules.md` (tim, guard, git, worktree), `devices.md` (device & alat), `build-release.md`, `credentials.md`, `report-format.md` |
| `agents/` | Peran agen (model, tugas, larangan) |
| `bin/` | Skrip pembantu (tabel di [docs/alat.md](docs/alat.md)) |
| `src/agent/` | Runtime agentic (DDD): `workflow`, `execution`, `governance`, `integration`, `interfaces/cli` |
| `config/runtime.yaml` | Flow per perintah, izin per peran, gate, provider, batas (dicek `agent validate-config`) |
| `evals/` | Skenario eval per peran pada runtime nyata dengan model scripted (`agent eval`) |
| `examples/` | Tiket + skrip model untuk demo dry-run |
| `tests/py/` | Tes Python: domain (tanpa I/O), aplikasi, infrastruktur, e2e CLI |
| `adapters/claude-code/` | Opsional, khusus harness: `install.sh`, `hooks/guard.sh` (pagar keamanan), template instruksi. Symlink di path lama tetap berfungsi |
| `ios-runner/` | XCUITest runner untuk iOS |
| `tests/` | Tes skrip & guard: `bash tests/run.sh` (sebagian butuh macOS) |
| `docs/` | Panduan lengkap (alur kerja, tim agen, pagar, alat, pasang, masalah umum), rancangan ([design-summary.md](docs/design-summary.md)), spec dan rencana implementasi |

## Merawat dokumen ini

README + folder `docs/` adalah pintu masuk untuk pemula. README tetap singkat (mulai cepat, istilah, daftar isi); detail ada di `docs/<topik>.md` yang ditautkan dari Daftar isi. **Setiap perubahan workflow atau alat wajib memperbarui README atau halaman `docs/` yang sesuai di commit yang sama**: perintah atau flag baru, skrip `bin/` baru, alat device baru, atau aturan keamanan baru. `tests/readme_test.sh` gagal bila ada perintah, skrip `bin/`, atau MCP yang belum disebut di README maupun `docs/*.md`. Detail teknis tetap di `skills/` dan `agents/`; dokumen ini cukup menjelaskan apa, kapan, dan contoh.
