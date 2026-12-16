# Blueprint & Skrip Produksi Video SmartPustaka (60 Detik)

Dokumen ini merinci rencana produksi paket video demonstrasi teknis (`docs/smartpustaka-live-demo.mp4`) dan video promosi terkomposisi 60 detik (`docs/smartpustaka-promo-60s.mp4`) untuk aplikasi web **SmartPustaka** yang tayang langsung di https://smartpustaka.vercel.app/.

## 1. Spesifikasi Visual & Teknis

- **Target Aplikasi:** https://smartpustaka.vercel.app/ (warm-up pra-rekam dilakukan satu kali untuk mencegah *cold-start* fungsi serverless Vercel).
- **Sistem Desain (*Botanical Frosted Glass*):**
  - **Latar Utama:** `#F7F4EE` dengan gradien lembut ruang baca (`#F4F1EA` → `#EAEFE9` → `#F3EFE6`) dan permukaan kaca buram (`rgba(255, 255, 255, 0.72)` + `blur(14px)`).
  - **Teks & Tinta:** Primer `#1F1B16`, Sekunder `#5E554A`, Muted `#70675C`.
  - **Aksen Zamrud Referensi:** `#006B54` (hover `#005541`).
  - **Tipografi:** *Newsreader* (serif tajuk editorial), *Instrument Sans* (antarmuka & lower-third), *JetBrains Mono* (nomor panggil `KAT·019`, skor kemiripan TF-IDF, dan angka KPI tabular).
- **Standar Rekaman & Render:**
  - **Tahap 2 (`/video-demo`):** Resolusi panggung desktop `1440×900` (rasio `16:10`), kursor teranimasi halus (*smootherstep*), dan *auto-zoom* (`1.35x`–`1.85x`) pada elemen aksi utama tanpa intro/outro promosi.
  - **Tahap 3 (`/media-use`):** Narasi Bahasa Indonesia jernih per segmen (`assets/voice/*.wav`) dengan pencatatan durasi eksak pada `audio_meta.json`, dipadukan musik latar *ambient academic lo-fi* bervolume rendah dengan *ducking* otomatis saat narator berbicara.
  - **Tahap 4 (`/hyperframes`):** Kanvas `1920×1080` pada `30 fps`, durasi tepat `60.0` detik (`data-duration="60"`), memadukan *motion graphic* Hook (00:00–00:05), klip rekaman langsung berlabel *lower-third* yang disinkronkan terhadap durasi VO (00:05–00:48), serta layar penutup CTA (00:48–01:00).

---

## 2. Tabel Storyboard, Naskah Voiceover (VO), & Koreografi Browser

| Segmen | Rentang Waktu | Durasi | Lower-Third / Visual | Naskah Voiceover (Bahasa Indonesia) | Rangkaian Aksi Browser / Motion |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Hook** | `00:00–00:08.2` | `8.2s` | **SMARTPUSTAKA · PERPUSTAKAAN KAMPUS DIGITAL** | Audio VO Google AI Studio (`01_hook.wav`, `7.91s`) | Motion graphic pembuka berlatar `#F7F4EE`, badge kontras *Takut stok habis di kampus? -> Cek & sewa online*, judul *"Cek stok buku kampus dan ajukan sewa dari mana saja."*, dan subjudul *"Rekomendasi sesuai riwayat & tren kampus, ambil buku cukup tunjukkan kode QR."* |
| **2A. Cek Stok & Katalog** | `00:08.2–00:19.5` | `11.3s` | `CEK STOK & KATALOG` · **Pantau Stok Fisik Real-Time** | Audio VO Google AI Studio (`02_segmen_a.wav`, `10.98s`) | 1. Buka `/` dan `/katalog` (120+ koleksi kampus bersampul).<br>2. Cari `"Data"`, buka detail monograf `/katalog/19`, scroll ke **Buku Serupa**. |
| **2B. Rekomendasi & Sewa** | `00:19.5–00:33.5` | `14.0s` | `FITUR UNGGULAN AI` · **Rekomendasi Riwayat & Tren Minat** | Audio VO Google AI Studio (`03_segmen_b.wav`, `12.82s`) | *Trim* awal login, langsung tampilkan `/rekomendasi` (skor kecocokan riwayat & tren minat) lalu klik **Pinjam Buku**. |
| **2C. ACC Petugas -> Kode QR & Analitik** | `00:33.5–00:48.0` | `14.5s` | `SEWA ONLINE & QR` · **ACC Petugas & Ambil Pakai Kode QR** | Audio VO Google AI Studio (`04_segmen_c.wav`, `12.89s`) | 1. *Trim* login petugas, langsung tampilkan klik **Setujui (ACC)** di `/sirkulasi`.<br>2. Tampilkan **Modal Kode QR Bukti Pinjam** (`SP-TRX-189`).<br>3. Tutup dengan kartu KPI & grafik distribusi kategori di `/analytics/laporan`. |
| **3. Call to Action (CTA)** | `00:48.0–01:00.0` | `12.0s` | **smartpustaka.vercel.app** · *Akses Langsung* | Audio VO Google AI Studio (`05_cta.wav`, `10.31s`) | Judul *"Cek stok, dapat rekomendasi cerdas, dan ambil buku lebih praktis."* dengan 3 kartu keunggulan (*Pantau Stok & Booking Daring*, *Sesuai Riwayat & Tren Kampus*, *ACC Cepat & Bukti Kode QR*) dan lencana `Kunjungi https://smartpustaka.vercel.app/`. |

---

## 3. Rincian Akun Uji & Penanganan State Live

- **Akun Anggota:** `rosiqulfaiq@gmail.com` / `123456`
- **Akun Petugas/Pengelola:** `rifa@example.com` / `123456`
- **Idempotensi Sirkulasi Live:** Pada Segmen B, skrip memilih tombol `Pinjam Buku` aktif pertama pada koleksi yang belum sedang diajukan oleh anggota, sehingga klik `Pinjam Buku` menghasilkan transaksi `menunggu` baru yang langsung disetujui (`Setujui`) oleh petugas pada Segmen C.

---

## 4. Durasi Eksak Aset Audio (`/media-use` — `docs/audio/audio_meta.json`)

| ID Segmen | File Audio | Slot Timeline | Durasi Eksak (`ffprobe`) | Sumber Audio |
| :--- | :--- | :--- | :--- | :--- |
| `01_hook` | `docs/audio/01_hook.wav` | `00:00–00:08.2` (`8.2s`) | **`7.910s`** | Google AI Studio (`24 kHz`, mono) |
| `02_segmen_a` | `docs/audio/02_segmen_a.wav` | `00:08.2–00:19.5` (`11.3s`) | **`10.980s`** | Google AI Studio (`24 kHz`, mono) |
| `03_segmen_b` | `docs/audio/03_segmen_b.wav` | `00:19.5–00:33.5` (`14.0s`) | **`12.820s`** | Google AI Studio (`24 kHz`, mono) |
| `04_segmen_c` | `docs/audio/04_segmen_c.wav` | `00:33.5–00:48.0` (`14.5s`) | **`12.890s`** | Google AI Studio (`24 kHz`, mono) |
| `05_cta` | `docs/audio/05_cta.wav` | `00:48.0–01:00.0` (`12.0s`) | **`10.310s`** | Google AI Studio (`24 kHz`, mono) |
| **Total VO** | **5 Segmen Narasi** | **`60.0s`** | **`54.910s`** | Bahasa Indonesia |
| `bgm_bed` | `docs/audio/bgm_ambient_lofi.wav` | `00:00–01:00` (`60.0s`) | **`62.180s`** | *Ambient Academic Lo-Fi* (`84 BPM`, carved & ducked) |

---

## 5. Pemetaan Output Artefak

1. `docs/video-storyboard.md` — Dokumen rencana produksi dan koreografi lengkap.
2. `docs/video-storyboard.json` — Spesifikasi terstruktur mesin untuk pipeline TTS (`/media-use`), perekaman (`/video-demo`), dan perakitan timeline (`/hyperframes`).
3. `docs/smartpustaka-live-demo.mp4` — Rekaman demo teknis murni resolusi desktop (`1440×900`) tanpa intro/outro promosi untuk cadangan presentasi akademik.
4. `docs/smartpustaka-promo-60s.mp4` — Video promosi final `1920×1080` berdurasi `60.0` detik lengkap dengan motion graphic Hook, rekaman layar tersinkronisasi VO, label *lower-third*, musik latar *ambient academic lo-fi*, dan layar penutup CTA.
